from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tana_audit_harness.config import parse_claims, parse_config

# A fake key used only in tests. Deliberately not shaped like any real provider key.
FAKE_KEY = "tana-test-secret-value-7f3a9c"


def verdict(v="HOLDS", c="high", r="because", **extra):
    d = {"verdict": v, "confidence": c, "reasoning": r}
    d.update(extra)
    return d


def mock_route(name, script=None, default=None, model=None, timeout_s=5, required=True):
    route = {"name": name, "type": "mock", "timeout_s": timeout_s, "required": required}
    if script is not None:
        route["script"] = script
    if default is not None:
        route["default"] = default
    if model is not None:
        route["model"] = model
    return route


def make_config(routes, waivers=None, **extra):
    data = {"routes": routes}
    if waivers is not None:
        data["waivers"] = waivers
    data.update(extra)
    return parse_config(data)


def make_claims(*items):
    return parse_claims(list(items))


def py_arbiter(code: str, timeout_s: float = 30):
    return {"argv": ["{python}", "-c", code], "timeout_s": timeout_s}


class FakeServer:
    """Local HTTP server on 127.0.0.1:0 with a scripted behaviour."""

    def __init__(self):
        self.behaviour = "ok"
        self.reply_text = json.dumps(verdict())
        self.reply_model = "model-x-served"
        self.delay_s = 0.0
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # silence
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                outer.requests.append(
                    {
                        "path": self.path,
                        # HTTP header names are case-insensitive; normalise for assertions.
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": json.loads(body),
                    }
                )
                if outer.delay_s:
                    time.sleep(outer.delay_s)
                b = outer.behaviour
                if b == "500":
                    # Echo the auth headers back: the harness must redact them.
                    echo = f"boom auth={self.headers.get('Authorization')} key={self.headers.get('x-api-key')}"
                    self._send(500, echo.encode())
                elif b == "malformed":
                    self._send(200, b"{not json at all")
                elif b == "badshape":
                    self._send(200, json.dumps({"unexpected": True}).encode())
                elif self.path.endswith("/v1/messages"):
                    payload = {
                        "model": outer.reply_model,
                        "content": [{"type": "text", "text": outer.reply_text}],
                    }
                    self._send(200, json.dumps(payload).encode())
                else:
                    payload = {
                        "model": outer.reply_model,
                        "choices": [{"message": {"role": "assistant", "content": outer.reply_text}}],
                    }
                    self._send(200, json.dumps(payload).encode())

            def _send(self, code, data):
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server():
    s = FakeServer()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def fake_key(monkeypatch):
    monkeypatch.setenv("TANA_TEST_KEY", FAKE_KEY)
    return FAKE_KEY
