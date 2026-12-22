"""Stub only the Ollama transport. No network or installed model is required."""
import json
import random

import pytest

import local_ai
from tests.factories import make_invoice


def test_structured_ollama_sample(monkeypatch):
    sample = make_invoice(random.Random(42), number="EV-0001")
    def fake_post(path, payload):
        assert payload["model"] == local_ai.MODEL
        if path == "/api/show":
            return {"details": {"family": "qwen2"}}
        assert path == "/api/chat" and payload["stream"] is False
        assert "EV-0001" in payload["messages"][1]["content"]
        assert "line_items" in payload["format"]["required"]
        result = {f: {"value": sample[f], "confidence": 0.95, "evidence": str(sample[f])} for f in local_ai.FIELDS}
        result["line_items"] = sample["line_items"]
        return {"done": True, "message": {"content": json.dumps(result, default=float)}}
    monkeypatch.setattr(local_ai, "post", fake_post)
    assert local_ai.check()


def test_reject_remote_model(monkeypatch):
    def remote(path, payload):
        assert path == "/api/show"
        return {"remote_host": "remote.example", "details": {"family": "qwen2"}}
    monkeypatch.setattr(local_ai, "post", remote)
    with pytest.raises(RuntimeError):
        local_ai.OllamaClient().complete("system", "data")


def test_offline_does_not_count_as_ai_success(monkeypatch):
    def offline(*args):
        raise ConnectionRefusedError()
    monkeypatch.setattr(local_ai, "post", offline)
    assert not local_ai.check()
