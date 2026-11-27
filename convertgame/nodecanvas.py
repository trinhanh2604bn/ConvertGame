"""NodeCanvas bridge: "image → clean game assets" (branch B in PLAN.md).

Talks to the NodeCanvas MCP server (https://node-canvas.replit.app/mcp) with the official `mcp`
SDK and OAuth 2.1 (dynamic client registration + PKCE). The user signs in once in the browser with
the Google account their NodeCanvas admin invited; tokens are kept on this machine only
(~/.convertgame/nodecanvas_auth.json), never in the repo or a workspace.

Flow for one screenshot / texture:
  create_project → upload image → image node → extract node → detect → build asset sheet
  → run_generate_node (clean assets, spends NodeCanvas provider quota) → download PNGs → manifest
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

SERVER = os.environ.get("NODECANVAS_MCP_URL", "https://node-canvas.replit.app/mcp")
AUTH_FILE = Path(os.environ.get("CONVERTGAME_HOME", Path.home() / ".convertgame")) / "nodecanvas_auth.json"

_BRIDGES: dict[str, "NodeCanvasBridge"] = {}
_BRIDGES_LOCK = threading.Lock()


def get_bridge(callback_url: str) -> "NodeCanvasBridge":
    """Studio, login status and OAuth callback must share the same pending future."""
    key = callback_url.rstrip("/")
    with _BRIDGES_LOCK:
        if key not in _BRIDGES:
            _BRIDGES[key] = NodeCanvasBridge(key)
        return _BRIDGES[key]


class _FileStorage:
    """mcp TokenStorage backed by a JSON file in the user's home folder."""

    def __init__(self, path: Path):
        self.path = path

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    async def get_tokens(self):
        from mcp.shared.auth import OAuthToken
        d = self._load().get("tokens")
        return OAuthToken.model_validate(d) if d else None

    async def set_tokens(self, tokens) -> None:
        d = self._load()
        d["tokens"] = tokens.model_dump(mode="json", exclude_none=True)
        self._save(d)

    async def get_client_info(self):
        from mcp.shared.auth import OAuthClientInformationFull
        d = self._load().get("client")
        return OAuthClientInformationFull.model_validate(d) if d else None

    async def set_client_info(self, info) -> None:
        d = self._load()
        d["client"] = info.model_dump(mode="json", exclude_none=True)
        self._save(d)


class NodeCanvasBridge:
    """Runs MCP calls on a private asyncio loop so the (sync) web server can use it from threads."""

    def __init__(self, callback_url: str):
        self.callback_url = callback_url
        self.auth_url: str | None = None  # set while waiting for the user to sign in
        self._pending: asyncio.Future | None = None
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True, name="nodecanvas-loop").start()
        self._lock = threading.Lock()

    # ---------- OAuth ----------
    def signed_in(self) -> bool:
        return bool(_FileStorage(AUTH_FILE)._load().get("tokens"))

    def sign_out(self) -> None:
        AUTH_FILE.unlink(missing_ok=True)

    def complete_auth(self, code: str, state: str | None) -> bool:
        fut = self._pending
        if not fut or fut.done():
            return False
        from mcp.shared.auth import AuthorizationCodeResult
        self._loop.call_soon_threadsafe(fut.set_result, AuthorizationCodeResult(code=code, state=state))
        return True

    def _provider(self):
        from mcp.client.auth import OAuthClientProvider
        from mcp.shared.auth import OAuthClientMetadata

        async def redirect_handler(url: str) -> None:
            self.auth_url = url  # the UI shows this as a "Đăng nhập NodeCanvas" link

        async def callback_handler():
            self._pending = self._loop.create_future()
            try:
                return await asyncio.wait_for(self._pending, timeout=600)
            finally:
                self.auth_url = None
                self._pending = None

        meta = OAuthClientMetadata(
            client_name="ConvertGame (local)",
            redirect_uris=[self.callback_url],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            token_endpoint_auth_method="client_secret_post",
        )
        return OAuthClientProvider(server_url=SERVER, client_metadata=meta, storage=_FileStorage(AUTH_FILE),
                                   redirect_handler=redirect_handler, callback_handler=callback_handler)

    # ---------- tool calls ----------
    async def _call_many(self, calls: list[tuple[str, dict]], timeout: float) -> list[Any]:
        from mcp import ClientSession
        from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
        import httpx2

        http = create_mcp_http_client(auth=self._provider(), timeout=httpx2.Timeout(timeout, connect=30))
        async with http, streamable_http_client(SERVER, http_client=http) as streams:
            read, write = streams[0], streams[1]
            async with ClientSession(read, write) as session:
                await session.initialize()
                out = []
                for name, args in calls:
                    res = await session.call_tool(name, args, read_timeout_seconds=timeout)
                    out.append(_tool_result(name, res))
                return out

    def call(self, name: str, args: dict | None = None, timeout: float = 300) -> Any:
        return self.call_many([(name, args or {})], timeout)[0]

    def call_many(self, calls: list[tuple[str, dict]], timeout: float = 300) -> list[Any]:
        # Only one OAuth flow can own this callback at a time. Login and Studio
        # generation share this bridge, but must not replace each other's future.
        with self._lock:
            fut = asyncio.run_coroutine_threadsafe(self._call_many(calls, timeout), self._loop)
            try:
                return fut.result(timeout=timeout * max(1, len(calls)) + 660)
            except BaseException as exc:
                fut.cancel()
                def timed_out(error):
                    return isinstance(error, TimeoutError) or any(timed_out(x) for x in getattr(error, "exceptions", []))
                if timed_out(exc):
                    raise RuntimeError("Đăng nhập NodeCanvas hoặc kết nối đã hết thời gian. Mở Ảnh → Asset, đăng nhập lại rồi thử lại yêu cầu; chưa có asset được tạo.") from exc
                raise


def _tool_result(name: str, res) -> Any:
    if getattr(res, "isError", False):
        text = " ".join(getattr(c, "text", "") for c in res.content)
        raise RuntimeError(f"NodeCanvas {name}: {text[:400]}")
    sc = getattr(res, "structuredContent", None)
    if sc is not None:
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    texts = [getattr(c, "text", "") for c in res.content if getattr(c, "type", "") == "text"]
    parsed = []
    for t in texts:
        try:
            parsed.append(json.loads(t))
        except ValueError:
            parsed.append(t)
    return parsed[0] if len(parsed) == 1 else parsed


# ---------------------------------------------------------------------------------------------
def upload_files(url: str, files: list[Path]) -> list[dict]:
    import httpx2
    handles = [("files", (f.name, f.open("rb"), "image/png")) for f in files]
    try:
        r = httpx2.post(url, files=handles, timeout=300)
    finally:
        for _, (_, fh, _) in handles:
            fh.close()
    r.raise_for_status()
    data = r.json()
    if data.get("errors"):
        raise RuntimeError(f"upload errors: {data['errors']}")
    return data["imported"]


def download(url: str, dest: Path) -> Path:
    import httpx2
    dest.parent.mkdir(parents=True, exist_ok=True)
    with httpx2.stream("GET", url, timeout=300, follow_redirects=True) as r:
        r.raise_for_status()
        with dest.open("wb") as f:
            for chunk in r.iter_bytes():
                f.write(chunk)
    return dest


def regenerate_from_image(bridge: NodeCanvasBridge, workspace: Path, image: Path, *, hint: str = "",
                          detail: str = "whole", provider: str = "codex", generate: bool = True,
                          log=print) -> dict:
    """Run the whole NodeCanvas extract → generate flow for one image and pull results into the workspace."""
    ws = Path(workspace)
    state_file = ws / "nodecanvas.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {"runs": []}

    def save():
        state_file.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")

    run: dict = {"image": str(image), "started": time.time(), "status": "starting", "hint": hint}
    state["runs"].append(run)
    save()
    log("nodecanvas: connecting (sign in in the browser if asked)")
    if not state.get("project_id"):
        p = bridge.call("create_project", {"name": f"ConvertGame · {ws.name}",
                                           "description": "Created by ConvertGame (image → game assets)"})
        state["project_id"] = p["id"]
        save()
    pid = state["project_id"]
    run["project_id"] = pid

    link = bridge.call("create_upload_link", {"project_id": pid, "kind": "image"})
    asset = upload_files(link["url"], [image])[0]
    log(f"nodecanvas: uploaded {image.name}")
    n_runs = len(state["runs"])
    img_node, ext_node = bridge.call_many([
        ("add_node", {"project_id": pid, "node_type": "image", "title": image.stem,
                      "data": {"assetId": asset["id"]}, "x": 0, "y": 600 * (n_runs - 1)}),
        ("add_node", {"project_id": pid, "node_type": "extract", "title": f"Extract · {image.stem}",
                      "x": 420, "y": 600 * (n_runs - 1)}),
    ])
    bridge.call("connect_nodes", {"project_id": pid, "source_id": img_node["id"], "target_id": ext_node["id"],
                                  "target_port": "image"})
    run.update(status="detecting", extract_node_id=ext_node["id"])
    save()
    detections = bridge.call("detect_extract_node", {"project_id": pid, "node_id": ext_node["id"], "hint": hint,
                                                    "detail": detail, "provider_id": provider}, timeout=600)
    detections = detections if isinstance(detections, list) else [detections]
    run["detections"] = [{k: d.get(k) for k in ("index", "name", "count", "layer", "ticked", "deliver", "make3d")}
                         for d in detections if isinstance(d, dict)]
    log(f"nodecanvas: detected {len(run['detections'])} asset group(s)")
    run["status"] = "building"
    save()
    bridge.call("build_extract_workflow", {"project_id": pid, "node_id": ext_node["id"], "wait": False})
    deadline = time.time() + 1800
    build = {}
    while time.time() < deadline:
        time.sleep(15)
        build = bridge.call("extract_build_status", {"project_id": pid, "node_id": ext_node["id"]})
        if build.get("status") != "running":
            break
    if build.get("status") != "done":
        run.update(status="error", error=f"build: {build.get('status')} {build.get('error', '')}")
        save()
        raise RuntimeError(run["error"])
    result = build.get("result") or build
    gen_node = result.get("generate_node_id")
    run.update(status="built", generate_node_id=gen_node, collection_node_id=result.get("collection_node_id"))
    save()
    if not (generate and gen_node):
        run["status"] = "done"
        save()
        return run
    log("nodecanvas: generating clean assets (spends provider quota, several minutes)")
    run["status"] = "generating"
    save()
    # start without waiting (a 3–5 min wait outlives MCP request timeouts), then poll the batch
    started = bridge.call("run_generate_node", {"project_id": pid, "node_id": gen_node, "wait": False})
    run["result_node_id"] = started.get("result_node_id") if isinstance(started, dict) else None
    batch = None
    deadline = time.time() + 1800
    while time.time() < deadline:
        time.sleep(15)
        batches = bridge.call("list_generations", {"project_id": pid})
        batches = batches if isinstance(batches, list) else [batches]
        mine = [b for b in batches if isinstance(b, dict) and b.get("generate_node_id") == gen_node]
        if mine:
            batch = max(mine, key=lambda b: b.get("created_at", ""))
            run["progress"] = f"{batch.get('completed_count', 0)}/{batch.get('expected_count', '?')}"
            save()
            if batch.get("status") in ("completed", "failed", "cancelled"):
                break
    if not batch or batch.get("status") != "completed":
        run.update(status="error", error=f"generation: {batch.get('status') if batch else 'not found'}")
        save()
        raise RuntimeError(run["error"])
    tasks = bridge.call("get_generation_tasks", {"batch_id": batch["id"]})
    run["status"] = "downloading"
    save()
    run["downloaded"] = pull_generated(bridge, ws, pid, tasks, log=log)
    run.update(status="done", finished=time.time())
    save()
    return run


def _generated_asset_ids(gen: Any) -> list[str]:
    """Collect asset ids of finished images from a run_generate_node result (shape-tolerant)."""
    ids: list[str] = []

    def walk(x):
        if isinstance(x, dict):
            for k in ("asset_id", "assetId", "output_asset_id", "result_asset_id"):
                v = x.get(k)
                if isinstance(v, str) and v not in ids:
                    ids.append(v)
            for k in ("asset_ids", "output_asset_ids", "assets"):
                v = x.get(k)
                if isinstance(v, list):
                    for item in v:
                        if isinstance(item, str) and item not in ids:
                            ids.append(item)
                        else:
                            walk(item)
            for v in x.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(gen)
    return ids


def pull_generated(bridge: NodeCanvasBridge, ws: Path, project_id: str, gen: Any, log=print) -> list[dict]:
    """Download generated images into output/regenerated/ and register them in manifest.json."""
    from .manifest import Asset

    ids = _generated_asset_ids(gen)
    if not ids:
        return []
    metas = bridge.call_many([("get_asset", {"asset_id": i}) for i in ids])
    links = bridge.call_many([("create_download_link", {"asset_id": i, "kind": "image"}) for i in ids])
    out_dir = ws / "output" / "regenerated"
    got = []
    for aid, meta, link in zip(ids, metas, links):
        name = (meta.get("name") if isinstance(meta, dict) else None) or aid
        stem = "".join(c if c.isalnum() or c in "-_ " else "_" for c in Path(name).stem)[:80] or aid
        dest = out_dir / f"{stem}_{aid[:6]}.png"
        download(link["url"], dest)
        from .postprocess import clean_halo
        cleaned = clean_halo(dest)  # strip the generator's glow, trim; original kept in raw/
        meta = meta if isinstance(meta, dict) else {}
        w, h = cleaned.get("size") or (meta.get("width"), meta.get("height"))
        got.append({"asset_id": aid, "file": dest.relative_to(ws / "output").as_posix(), "w": w, "h": h,
                    "tags": meta.get("tags") if isinstance(meta, dict) else None,
                    "halo_removed": cleaned.get("halo_pixels_removed")})
    log(f"nodecanvas: downloaded {len(got)} asset(s)")
    # register in manifest (origin=regenerated keeps them apart from extracted originals)
    mf = ws / "manifest.json"
    if mf.exists():
        data = json.loads(mf.read_text(encoding="utf-8"))
        known = {a["path"] for a in data["assets"]}
        for g in got:
            if g["file"] in known:
                continue
            a = Asset("sprite", g["file"], f"nodecanvas:{project_id}/{g['asset_id']}", subtype="regenerated",
                      origin="regenerated", meta={"w": g["w"], "h": g["h"], "nodecanvas_asset": g["asset_id"],
                                                  "nodecanvas_project": project_id, "tags": g["tags"]})
            from dataclasses import asdict
            data["assets"].append(asdict(a))
        tmp = mf.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(mf)
    return got
