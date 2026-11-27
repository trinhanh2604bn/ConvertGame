"""Write a Game Design Document (GDD) from game_digest.md with an LLM.

Providers (first available wins, or pick with provider=):
- "claude": official `anthropic` SDK (pip extra `ai`). Credentials from ANTHROPIC_API_KEY or an
  `ant auth login` profile. Model claude-opus-5-5, streamed, adaptive thinking, server-side refusal fallback.
- "gemini": GEMINI_API_KEYS in .env (free tier keys, rotated on quota errors), REST.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")

SYSTEM = """Bạn là game designer kỳ cựu kiêm kỹ sư Unity. Người dùng là studio sở hữu game này và đã mất tài liệu thiết kế;
họ cần GDD để làm lại game. Bạn nhận một "game digest" được trích tự động từ APK: tên asset, audio, code map
(tên class/field/method, không có thân hàm vì là IL2CPP), scene/prefab kèm dữ liệu component, chuỗi chữ.

Viết GDD bằng tiếng Việt, định dạng Markdown, gồm:
1. Tổng quan (thể loại, nền tảng, góc nhìn, phong cách hình ảnh, đối tượng người chơi)
2. Core loop và luật chơi chi tiết (thao tác, điều kiện thắng/thua, hệ thống điểm/thời gian)
3. Cấu trúc màn chơi / tiến trình (level, độ khó, challenge, unlock)
4. Hệ thống phụ: booster, tiền tệ, phần thưởng, kinh tế, quảng cáo, IAP, daily/challenge
5. Màn hình & luồng UI (liệt kê từng màn, nút chính, popup) kèm sơ đồ luồng dạng danh sách
6. Âm thanh (map file audio vào sự kiện game)
7. Danh sách asset cần cho bản làm lại (nhóm theo màn hình/hệ thống, dẫn tên file có thật)
8. Kiến trúc code đề xuất (map class gốc → trách nhiệm, thứ tự triển khai)
9. Điều chưa chắc chắn và cách kiểm chứng (chơi thử bản gốc, đọc hàm X trong Ghidra theo RVA...)

Quy tắc: mỗi khẳng định phải dựa trên bằng chứng trong digest; trích tên class/asset/prefab làm bằng chứng
trong ngoặc `code`. Phần suy luận thì ghi rõ "(suy luận)". Không bịa số liệu; nếu không có thì nói không có."""


def available_providers() -> list[str]:
    import importlib.util

    out = []
    if importlib.util.find_spec("anthropic"):  # cheap check; importing the SDK takes seconds on Windows
        has_creds = (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
                     or (Path.home() / ".config" / "anthropic").is_dir())  # `ant auth login` profile
        if has_creds:
            out.append("claude")
    from .keys import gemini_keys
    if gemini_keys():
        out.append("gemini")
    return out


def claude_text(system: str, user: str, effort: str = "high") -> tuple[str, str]:
    import anthropic

    client = anthropic.Anthropic()
    with client.beta.messages.stream(
        model=CLAUDE_MODEL,
        max_tokens=64000,
        thinking={"type": "adaptive"},
        output_config={"effort": effort},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # if a safety classifier declines, the API retries on a fallback model
        system=system,
        messages=[{"role": "user", "content": user}],
    ) as stream:
        msg = stream.get_final_message()
    if msg.stop_reason == "refusal":
        raise RuntimeError("Claude từ chối yêu cầu này")
    text = "".join(b.text for b in msg.content if b.type == "text")
    if msg.stop_reason == "max_tokens":
        text += "\n\n…(bị cắt do giới hạn độ dài)"
    return text, f"claude:{msg.model}"


def claude_with_images(system: str, user: str, images: list[tuple[bytes, str]]) -> tuple[str, str]:
    """Claude with a few images (e.g. key frames of a gameplay video). images: [(bytes, media_type)]."""
    import base64

    import anthropic

    content = [{"type": "image", "source": {"type": "base64", "media_type": mt,
                                            "data": base64.standard_b64encode(b).decode()}} for b, mt in images]
    content.append({"type": "text", "text": user})
    client = anthropic.Anthropic()
    with client.beta.messages.stream(
        model=CLAUDE_MODEL, max_tokens=32000, thinking={"type": "adaptive"}, output_config={"effort": "high"},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        system=system, messages=[{"role": "user", "content": content}],
    ) as stream:
        msg = stream.get_final_message()
    if msg.stop_reason == "refusal":
        raise RuntimeError("Claude từ chối yêu cầu này")
    return "".join(b.text for b in msg.content if b.type == "text"), f"claude:{msg.model}"


def gemini_text(system: str, user: str, json_mode: bool = False,
                inline: list[tuple[bytes, str]] | None = None) -> tuple[str, str]:
    import base64

    from .keys import generate
    cfg = {"temperature": 0.3, "maxOutputTokens": 32768}
    if json_mode:
        cfg["response_mime_type"] = "application/json"
    parts = [{"inline_data": {"mime_type": mt, "data": base64.b64encode(b).decode()}} for b, mt in (inline or [])]
    parts.append({"text": user})
    body = {"system_instruction": {"parts": [{"text": system}]},
            "contents": [{"parts": parts}], "generationConfig": cfg}
    resp, model = generate(body)  # streamed; rotates keys / models on quota errors, retired or stalled models
    cand = (resp.get("candidates") or [{}])[0]
    parts = (cand.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts)
    if not text.strip():
        raise RuntimeError(f"Gemini không trả nội dung (finishReason={cand.get('finishReason')}; "
                           "model 'nghĩ' hết số token cho phép)")
    return text, f"gemini:{model}"


def ask(system: str, user: str, provider: str | None = None, json_mode: bool = False) -> tuple[str, str]:
    """Run a prompt on the first available provider (or the one asked for). Returns (text, used)."""
    providers = available_providers()
    order = [provider] if provider else providers
    if provider and provider not in providers:
        raise RuntimeError(f"Provider '{provider}' chưa sẵn sàng (có: {providers or 'không có'})")
    if not order:
        raise RuntimeError("Chưa có AI: cài extra `ai` + ANTHROPIC_API_KEY, hoặc điền GEMINI_API_KEYS trong .env")
    errors = []
    for p in order:
        try:
            return claude_text(system, user) if p == "claude" else gemini_text(system, user, json_mode)
        except Exception as e:
            errors.append(f"{p}: {e}")
    raise RuntimeError("; ".join(errors))


def _claude(digest: str) -> tuple[str, str]:
    return claude_text(SYSTEM, f"<game_digest>\n{digest}\n</game_digest>\n\nHãy viết GDD.")


def _gemini(digest: str) -> tuple[str, str]:
    return gemini_text(SYSTEM, f"<game_digest>\n{digest}\n</game_digest>\n\nHãy viết GDD.")


def write_gdd(workspace: Path, provider: str | None = None) -> Path:
    ws = Path(workspace)
    digest_file = ws / "game_digest.md"
    if not digest_file.exists():
        from .digest import build_digest
        build_digest(ws)
    digest = digest_file.read_text(encoding="utf-8")
    providers = available_providers()
    if provider:
        if provider not in providers:
            raise RuntimeError(f"Provider '{provider}' chưa sẵn sàng (có: {providers or 'không có'})")
        order = [provider]
    else:
        order = providers
    if not order:
        raise RuntimeError("Chưa có AI: cài extra `ai` + ANTHROPIC_API_KEY, hoặc điền GEMINI_API_KEYS trong .env")
    errors = []
    for p in order:
        try:
            text, used = _claude(digest) if p == "claude" else _gemini(digest)
            break
        except Exception as e:  # try the next provider (e.g. no Anthropic credentials → Gemini)
            errors.append(f"{p}: {e}")
    else:
        raise RuntimeError("; ".join(errors))
    out = ws / "gdd.md"
    out.write_text(f"<!-- generated by ConvertGame with {used} from game_digest.md -->\n\n{text}", encoding="utf-8")
    return out
