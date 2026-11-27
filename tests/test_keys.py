from __future__ import annotations

import io
import json
import urllib.error

import pytest

from convertgame import keys


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _sse(*texts: str) -> _Resp:
    lines = [f"data: {json.dumps({'candidates': [{'content': {'parts': [{'text': t}]}}]})}\n\n" for t in texts]
    return _Resp("".join(lines).encode())


def _http_error(code: int, body: dict) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("u", code, "err", {}, io.BytesIO(json.dumps(body).encode()))


def _model(req) -> str:
    return req.full_url.split("/models/")[1].split(":")[0]


QUOTA_MIN = {"error": {"status": "RESOURCE_EXHAUSTED", "details": [{"retryDelay": "17s"}],
                       "message": "Quota exceeded for metric generate_content_free_tier_requests per minute"}}
QUOTA_DAY = {"error": {"status": "RESOURCE_EXHAUSTED",
                       "message": "Quota exceeded: GenerateRequestsPerDayPerProjectPerModel-FreeTier"}}
GONE = {"error": {"code": 404, "message": "This model models/m-a is no longer available to new users."}}


@pytest.fixture()
def pool(tmp_path, monkeypatch):
    monkeypatch.setattr(keys, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setenv("GEMINI_API_KEYS", "k1, k2;k3")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_MODELS", "m-a,m-b")
    monkeypatch.setattr(keys, "_cursor", 0)
    return tmp_path


def test_parse_keys_and_models(pool, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k2")  # duplicates are ignored
    assert keys.gemini_keys() == ["k1", "k2", "k3"]
    assert keys.gemini_models() == ["m-a", "m-b"]
    assert keys.classify_error(429, json.dumps(QUOTA_MIN)) == ("minute", 18.0)
    assert keys.classify_error(429, json.dumps(QUOTA_DAY))[0] == "day"
    assert keys.classify_error(400, "API key not valid")[0] == "invalid"
    assert keys.classify_error(404, json.dumps(GONE))[0] == "model_gone"


def test_streamed_text_is_joined(pool, monkeypatch):
    monkeypatch.setattr(keys.urllib.request, "urlopen", lambda req, timeout=0: _sse("Hel", "lo"))
    resp, model = keys.generate({"contents": []})
    assert resp["candidates"][0]["content"]["parts"][0]["text"] == "Hello" and model == "m-a"


def test_rotates_on_quota_and_remembers(pool, monkeypatch):
    calls = []

    def fake_urlopen(req, timeout=0):
        k = req.headers["X-goog-api-key"]
        calls.append((k, _model(req)))
        if k == "k1":
            raise _http_error(429, QUOTA_DAY)
        if k == "k2":
            raise _http_error(429, QUOTA_MIN)
        return _sse("ok")

    monkeypatch.setattr(keys.urllib.request, "urlopen", fake_urlopen)
    resp, model = keys.generate({"contents": []})
    assert model == "m-a" and calls == [("k1", "m-a"), ("k2", "m-a"), ("k3", "m-a")]
    calls.clear()
    keys.generate({"contents": []})  # resting keys are skipped without spending a request
    assert calls == [("k3", "m-a")]
    st = keys.status()
    assert st["keys"] == 3 and st["resting"]["m-a"] == 2
    assert "k1" not in (pool / "state.json").read_text()  # only hashes are stored


def test_retired_model_is_skipped(pool, monkeypatch):
    calls = []

    def fake_urlopen(req, timeout=0):
        calls.append(_model(req))
        if _model(req) == "m-a":
            raise _http_error(404, GONE)
        return _sse("ok")

    monkeypatch.setattr(keys.urllib.request, "urlopen", fake_urlopen)
    assert keys.generate({"contents": []})[1] == "m-b"
    assert calls == ["m-a", "m-b"]  # one 404 is enough, not one per key
    calls.clear()
    keys.generate({"contents": []})
    assert calls == ["m-b"] and keys.status()["models_skipped"] == ["m-a"]


def test_stalled_model_rests_then_next(pool, monkeypatch):
    def fake_urlopen(req, timeout=0):
        if _model(req) == "m-a":
            raise TimeoutError("The read operation timed out")
        return _sse("ok")

    monkeypatch.setattr(keys.urllib.request, "urlopen", fake_urlopen)
    assert keys.generate({"contents": []}, timeout=1)[1] == "m-b"
    assert "m-a" in keys.status()["models_skipped"]


def test_gives_up_when_everything_is_out(pool, monkeypatch):
    monkeypatch.setattr(keys.urllib.request, "urlopen",
                        lambda req, timeout=0: (_ for _ in ()).throw(_http_error(429, QUOTA_DAY)))
    with pytest.raises(keys.AllKeysExhausted):
        keys.generate({"contents": []})
