"""A tiny fake of the Telegram Bot API, for tests. It really parses the multipart upload and keeps the received bytes."""
from __future__ import annotations

import hashlib
import json
import threading
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = "123456:TESTTOKEN_abcdef"


class FakeTelegram:
    def __init__(self):
        self.documents: list[dict] = []
        self.payloads: list = []
        self.edits: list = []   # {chat_id, caption, filename, sha256, size}
        self.messages: list[dict] = []
        self.updates: list[dict] = []
        self.fail_next: list[tuple[int, dict]] = []  # (status, json body) answered before behaving normally
        self.requests = 0
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status: int, body: dict):
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                with fake.lock:
                    fake.requests += 1
                    if fake.fail_next:
                        status, payload = fake.fail_next.pop(0)
                        return self._send(status, payload)
                prefix = f"/bot{TOKEN}/"
                if not self.path.startswith(prefix):
                    return self._send(401, {"ok": False, "error_code": 401, "description": "Unauthorized"})
                method = self.path[len(prefix):]
                if method == "getMe":
                    return self._send(200, {"ok": True, "result": {"id": 1, "is_bot": True, "first_name": "Test Bot", "username": "test_bot"}})
                if method == "sendMessage":
                    data = json.loads(body)
                    with fake.lock:
                        fake.messages.append(data)
                    return self._send(200, {"ok": True, "result": {"message_id": len(fake.messages)}})
                if method == "editMessageText":
                    data = json.loads(body)
                    with fake.lock:
                        fake.messages[data["message_id"] - 1]["text"] = data["text"]
                        fake.edits.append(data)
                    return self._send(200, {"ok": True, "result": {"message_id": data["message_id"]}})
                if method == "getUpdates":
                    data = json.loads(body)
                    offset = data.get("offset")
                    with fake.lock:
                        if offset is not None and offset < 0:
                            result = fake.updates[-1:]
                        else:
                            result = [u for u in fake.updates if offset is None or u["update_id"] >= offset]
                    return self._send(200, {"ok": True, "result": result})
                if method == "sendDocument":
                    ctype = self.headers.get("Content-Type", "")
                    message = BytesParser(policy=default).parsebytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + body)
                    fields, file_info = {}, None
                    for part in message.iter_parts():
                        name = part.get_param("name", header="content-disposition")
                        if part.get_filename():
                            payload = part.get_payload(decode=True)
                            file_info = {"filename": part.get_filename(), "sha256": hashlib.sha256(payload).hexdigest(), "size": len(payload)}
                        else:
                            fields[name] = part.get_payload(decode=True).decode("utf-8")  # Telegram reads fields as UTF-8
                    if not file_info:
                        return self._send(400, {"ok": False, "error_code": 400, "description": "Bad Request: no document"})
                    with fake.lock:
                        fake.documents.append({"chat_id": fields.get("chat_id"), "caption": fields.get("caption", ""),
                                               "silent": fields.get("disable_notification") == "true",
                                               "reply_to": fields.get("reply_to_message_id"), **file_info})
                        fake.payloads.append(payload)  # the bytes, so tests can open an uploaded zip
                    return self._send(200, {"ok": True, "result": {"message_id": len(fake.documents)}})
                return self._send(404, {"ok": False, "error_code": 404, "description": "Not Found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def add_message(self, chat_id, text, update_id=None):
        with self.lock:
            uid = update_id or (len(self.updates) + 1)
            self.updates.append({"update_id": uid, "message": {"chat": {"id": chat_id, "first_name": "Alex", "type": "private"}, "text": text}})
