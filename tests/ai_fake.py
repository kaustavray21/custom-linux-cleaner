"""A local fake of the Gemini REST API for tests (no network)."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeGemini:
    """Queue responses with ``answer(obj)`` / ``fail(status)``; inspect ``requests``."""

    def __init__(self):
        self.queue: list[tuple[int, dict]] = []
        self.requests: list[dict] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reply(self, status, obj):
                data = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                fake.requests.append({"method": "GET", "path": self.path, "key": self.headers.get("x-goog-api-key")})
                if "missing" in self.path:
                    return self._reply(404, {"error": {"message": "not found"}})
                self._reply(200, {"name": self.path})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n))
                fake.requests.append({"method": "POST", "path": self.path, "key": self.headers.get("x-goog-api-key"),
                                      "body": body})
                status, obj = fake.queue.pop(0) if fake.queue else (500, {"error": {"message": "no answer queued"}})
                self._reply(status, obj)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def answer(self, obj: dict) -> None:
        self.queue.append((200, {"candidates": [{"content": {"parts": [{"text": json.dumps(obj)}]},
                                                 "finishReason": "STOP"}]}))

    def fail(self, status: int, message: str = "boom") -> None:
        self.queue.append((status, {"error": {"message": message}}))

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
