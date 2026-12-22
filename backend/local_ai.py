"""Run one synthetic DocIntel check, or serve the local hybrid API with --serve."""
import argparse
import http.client
import json
import random
import tempfile
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path

from app.config import Settings
from app.extraction.llm import NUMERIC
from app.extraction.prompts import USER_TEMPLATE
from app.extraction.types import FIELDS
from app.main import create_app

MODEL = "qwen2.5:1.5b"
MAX_TEXT = 6000


def invoice_schema():
    def obj(props):
        return {"type": "object", "properties": props, "additionalProperties": False, "required": list(props)}
    string = {"type": ["string", "null"]}
    number = {"type": ["number", "null"]}
    fields = {f: obj({"value": number if f in NUMERIC else string,
                      "confidence": {"type": "number"}, "evidence": string}) for f in FIELDS}
    fields["line_items"] = {"type": "array", "items": obj({
        "description": string, "quantity": number, "unit_price": number, "amount": number})}
    return obj(fields)


def post(path, payload):
    conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=300)
    try:
        conn.request("POST", path, json.dumps(payload).encode(), {"Content-Type": "application/json"})
        reply = conn.getresponse()
        if reply.status != 200:
            raise RuntimeError(f"Ollama returned HTTP {reply.status}. Check 'ollama list' and the model name.")
        return json.loads(reply.read())
    finally:
        conn.close()


class OllamaClient:
    def __init__(self, capture=False):
        self.capture = capture  # Only keep the raw model response for the synthetic check.
        self.raw = {}
        self.calls = 0

    def complete(self, system, user):
        if len(user) > MAX_TEXT + len(USER_TEMPLATE.format(text="")):
            raise ValueError("Long invoice. Use the rules fallback.")
        info = post("/api/show", {"model": MODEL})
        if not isinstance(info, dict) or not info.get("details") or info.get("remote_host") or info.get("remote_model"):
            raise RuntimeError("A downloaded local model is required.")
        self.calls += 1
        reply = post("/api/chat", {"model": MODEL, "stream": False, "format": invoice_schema(),
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 2048}})
        if not reply.get("done") or reply.get("done_reason") == "length":
            raise ValueError("Incomplete response")
        content = reply["message"]["content"]
        data = json.loads(content)
        if not isinstance(data, dict) or any(not isinstance(data.get(f), dict) for f in FIELDS) or not isinstance(data.get("line_items"), list):
            raise ValueError("Unexpected response structure")
        if self.capture:
            self.raw = data
        return content


def local_app(folder, model, **overrides):
    settings = Settings(data_dir=folder, database_url="", extraction_mode="hybrid", workers=1,
                        llm_max_chars=MAX_TEXT + 1, anthropic_api_key="", llm_concurrency=1,
                        embedding_backend="hashing", **overrides)
    return create_app(settings, llm=model)


def equal(a, b):
    if isinstance(a, Decimal):
        try:
            return a == Decimal(str(b))
        except InvalidOperation:
            return False
    return a == b


def check():
    from fastapi.testclient import TestClient
    from tests.conftest import upload, wait_done
    from tests.factories import make_invoice, pdf_bytes

    expected = make_invoice(random.Random(42), number="EV-0001")
    model = OllamaClient(capture=True)
    print("Checking one synthetic invoice through DocIntel. The first load can take a few minutes.", flush=True)
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as folder:
        app = local_app(Path(folder), model, auth_required=False, api_keys=[])
        try:
            with TestClient(app) as c:
                doc = upload(c, "digital_000.pdf", pdf_bytes([expected]))["accepted"][0]["id"]
                result = wait_done(c, doc, timeout=650)
                if result["status"] == "failed":
                    print("Processing failed. Check the backend and retry.")
                    return False
                inv = c.get(f"/api/documents/{doc}/results").json()["invoices"][0]
        finally:
            for worker in app.state.ctx.queue.threads:
                worker.join(timeout=2)
            app.state.ctx.engine.dispose()

    def items_ok(items):
        rows = expected["line_items"]
        return (len(items) == len(rows) and all(isinstance(got, dict) and all(
            equal(v, got.get(k)) for k, v in row.items()) for row, got in zip(rows, items)))

    raw = sum(equal(expected[f], model.raw.get(f, {}).get("value")) for f in FIELDS)
    final = sum(equal(expected[f], inv.get(f)) for f in FIELDS)
    supported = [f for f in FIELDS if inv["field_meta"].get(f, {}).get("source") in ("llm", "llm+rule")]
    model_lines, final_lines = items_ok(model.raw.get("line_items", [])), items_ok(inv["line_items"])
    method = inv["extraction_method"]
    print(f"Method = {method} | Model calls = {model.calls} | Elapsed = {time.monotonic()-start:.1f} s")
    print(f"Model fields correct = {raw}/8 | Final fields correct = {final}/8")
    print("Fields supported by the model =", ", ".join(supported) or "none")
    print(f"Invoice = {inv['invoice_number']} | Total = {inv['total']} {inv['currency']}")
    print(f"Line items match | Model = {model_lines} | Final = {final_lines}")
    if method != "hybrid" or not supported:
        print("No verified model contribution. Check Ollama is running and run: ollama pull " + MODEL)
        return False
    print("LOCAL AI CONNECTED")
    return raw == final == len(supported) == 8 and model_lines and final_lines


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", action="store_true")
    print(f"Local model = {MODEL} | Endpoint = 127.0.0.1:11434")
    if parser.parse_args().serve:
        import uvicorn
        uvicorn.run(local_app(Path(__file__).resolve().parent / "data" / "ollama", OllamaClient()),
                    host="127.0.0.1", port=8000)
    elif check():
        print("SAMPLE PASSED (one synthetic invoice only)")
    else:
        raise SystemExit("Sample did not pass. Review the output above.")
