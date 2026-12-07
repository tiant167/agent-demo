"""The live client talks to whatever OpenAI-compatible base URL it is given."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from desk.llm import live_complete


def test_live_client_posts_chat_completions(monkeypatch):
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            seen["path"] = self.path
            seen["auth"] = self.headers.get("Authorization")
            seen["body"] = json.loads(self.rfile.read(length))
            payload = {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call-1",
                                    "type": "function",
                                    "function": {
                                        "name": "stay_quiet",
                                        "arguments": '{"reason": "ok"}',
                                    },
                                }
                            ],
                        }
                    }
                ]
            }
            raw = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, fmt, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{port}/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "demo-model")
    try:
        message = live_complete([{"role": "user", "content": "hi"}], [])
    finally:
        server.shutdown()
    assert seen["path"] == "/v1/chat/completions"
    assert seen["auth"] == "Bearer test-key"
    assert seen["body"]["model"] == "demo-model"
    assert message["tool_calls"][0]["function"]["name"] == "stay_quiet"
    assert "extra_content" not in message["tool_calls"][0]
    assert set(message["tool_calls"][0]) == {"id", "type", "function"}


def test_live_client_replays_thought_signature(monkeypatch):
    signature = "sig-look-plot"
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length))
            seen.append(body)
            if len(seen) == 1:
                self._send(
                    200,
                    {
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": None,
                                    "tool_calls": [
                                        {
                                            "id": "call-look",
                                            "type": "function",
                                            "function": {
                                                "name": "look_plot",
                                                "arguments": "{}",
                                            },
                                            "extra_content": {
                                                "google": {"thought_signature": signature}
                                            },
                                        },
                                        {
                                            "id": "call-quiet",
                                            "type": "function",
                                            "function": {
                                                "name": "stay_quiet",
                                                "arguments": '{"reason": "ok"}',
                                            },
                                        },
                                    ],
                                }
                            }
                        ]
                    },
                )
                return
            assistant = next(item for item in body["messages"] if item.get("role") == "assistant")
            calls = assistant.get("tool_calls") or []
            first = calls[0] if calls else {}
            got = ((first.get("extra_content") or {}).get("google") or {}).get("thought_signature")
            second_has_extra = len(calls) > 1 and "extra_content" in calls[1]
            if got != signature or second_has_extra:
                self._send(
                    400,
                    {
                        "error": {
                            "code": 400,
                            "message": (
                                "Function call is missing a thought_signature in functionCall parts. "
                                "function call `default_api:look_plot`"
                            ),
                            "status": "INVALID_ARGUMENT",
                        }
                    },
                )
                return
            self._send(
                200,
                {"choices": [{"message": {"role": "assistant", "content": "看完了", "tool_calls": []}}]},
            )

        def _send(self, status, payload):
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, fmt, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{port}/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "demo-model")
    try:
        first = live_complete([{"role": "user", "content": "看看这块地"}], [])
        second = live_complete(
            [
                {"role": "user", "content": "看看这块地"},
                first,
                {"role": "tool", "tool_call_id": "call-look", "content": "{}"},
                {"role": "tool", "tool_call_id": "call-quiet", "content": "{}"},
            ],
            [],
        )
    finally:
        server.shutdown()
    assert first["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == signature
    assert "extra_content" not in first["tool_calls"][1]
    replayed = seen[1]["messages"][1]["tool_calls"]
    assert replayed[0]["extra_content"]["google"]["thought_signature"] == signature
    assert "extra_content" not in replayed[1]
    assert second["content"] == "看完了"


def test_live_client_requires_a_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    try:
        live_complete([{"role": "user", "content": "hi"}], [])
    except RuntimeError as exc:
        assert "OPENAI_API_KEY" in str(exc)
    else:
        raise AssertionError("missing key should fail")
