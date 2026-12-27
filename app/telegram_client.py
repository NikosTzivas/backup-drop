"""A small Telegram Bot API client (only what this app needs).

- Files are streamed from disk (never loaded whole into RAM). A part is a byte range of the file: no copy is made.
- One connection per thread is kept open between requests, so a 20-part upload does not repeat the TLS handshake 20 times.
- The bot token is part of every URL, so every error text is scrubbed before anyone can see or log it.
- Transient problems (no internet, 5xx, "too many requests") are retried; a wrong token or chat is reported at once.
"""
from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

import requests

import throttle

from config import DEFAULT_API_BASE

Progress = Optional[Callable[[int, int], None]]  # (bytes sent, total bytes)


class TelegramError(Exception):
    def __init__(self, message: str, *, fatal: bool = False, retry_after: Optional[float] = None, code: Optional[int] = None):
        super().__init__(message)
        self.fatal = fatal
        self.retry_after = retry_after
        self.code = code


class MultipartStream:
    """multipart/form-data body that reads the file in pieces. requests sees __len__ and sets Content-Length."""

    PROGRESS_EVERY = 0.25  # seconds: the window reads progress once a second, 3000 callbacks per part were wasted work

    def __init__(self, fields: dict[str, str], file_field: str, path: Path, filename: str, progress: Progress = None,
                 offset: int = 0, length: Optional[int] = None, limiter=None):
        self.limiter = limiter
        self.boundary = uuid.uuid4().hex
        self.path = Path(path)
        size = self.path.stat().st_size
        self.offset = max(0, offset)
        self.total_file = max(0, min(size - self.offset, length)) if length is not None else max(0, size - self.offset)
        self.progress = progress
        self._last_report = 0.0
        head = b""
        for key, value in fields.items():
            head += (
                f"--{self.boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n"
            ).encode("utf-8")
        safe_name = filename.replace('"', "_").replace("\r", "_").replace("\n", "_")
        head += (
            f"--{self.boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{safe_name}\"\r\n"
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode("utf-8")
        self._head = head
        self._tail = f"\r\n--{self.boundary}--\r\n".encode("utf-8")
        self._len = len(self._head) + self.total_file + len(self._tail)
        self._pos = 0  # position in the whole body
        self._file = open(self.path, "rb")
        self._file.seek(self.offset)

    @property
    def content_type(self) -> str:
        return f"multipart/form-data; boundary={self.boundary}"

    def __len__(self) -> int:
        return self._len

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            size = self._len - self._pos
        limited = self.limiter is not None and self.limiter.rate() > 0
        if limited:
            size = min(size, throttle.CHUNK)  # giving back less than asked is fine, the caller reads again
        chunks = []
        while size > 0 and self._pos < self._len:
            if self._pos < len(self._head):
                chunk = self._head[self._pos:self._pos + size]
            elif self._pos < len(self._head) + self.total_file:
                chunk = self._file.read(min(size, 1024 * 256, len(self._head) + self.total_file - self._pos))
                if not chunk:  # the file got shorter while we read it
                    raise TelegramError("Το αρχείο άλλαξε ενώ στελνόταν. Ξαναδοκίμασε.")
            else:
                offset = self._pos - len(self._head) - self.total_file
                chunk = self._tail[offset:offset + size]
            chunks.append(chunk)
            self._pos += len(chunk)
            size -= len(chunk)
        data = b"".join(chunks)
        if limited:
            self.limiter.wait(len(data))
        if self.progress:
            now = time.monotonic()
            if now - self._last_report >= self.PROGRESS_EVERY or self._pos >= self._len:
                self._last_report = now
                self.progress(min(max(self._pos - len(self._head), 0), self.total_file), self.total_file)
        return data

    def close(self) -> None:
        self._file.close()


class Telegram:
    def __init__(self, token: str, chat_id: str, api_base: str = DEFAULT_API_BASE, *, sleep: Callable[[float], None] = time.sleep,
                 timeout: tuple[float, float] = (15, 300)):
        self._token = token
        self.chat_id = str(chat_id)
        self.api_base = (api_base or DEFAULT_API_BASE).rstrip("/")
        self._sleep = sleep
        self._timeout = timeout
        self._local = threading.local()  # a requests.Session is not meant to be shared between threads
        self._sessions: list = []
        self.limiter = None  # throttle.Limiter for file uploads; messages are tiny and never held back
        self.throttled = 0  # how many times Telegram answered «too many requests»

    # ---------- helpers ----------
    def _post(self, url: str, **kwargs) -> requests.Response:
        session = getattr(self._local, "session", None)
        if session is None:
            session = self._local.session = requests.Session()
            self._sessions.append(session)
        return session.post(url, **kwargs)

    def close(self) -> None:
        """Close the connections of every thread that used this client."""
        while self._sessions:
            self._sessions.pop().close()
        self._local = threading.local()

    def scrub(self, text: object) -> str:
        out = str(text)
        if self._token:
            out = out.replace(self._token, "***")
            out = out.replace(self._token.split(":")[0] + ":", "***:")
        return out

    def _url(self, method: str) -> str:
        return f"{self.api_base}/bot{self._token}/{method}"

    def _interpret(self, response: requests.Response) -> dict:
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.status_code == 200 and data.get("ok"):
            return data
        description = str(data.get("description") or response.reason or "άγνωστο σφάλμα")
        params = data.get("parameters") or {}
        code = response.status_code
        retry_after = params.get("retry_after")
        if code == 401:
            raise TelegramError("Το token δεν είναι σωστό (Unauthorized). Ξαναγράψε το από το @BotFather.", fatal=True, code=code)
        if code == 400 and "chat not found" in description.lower():
            raise TelegramError("Δεν βρέθηκε αυτό το chat. Στείλε πρώτα ένα μήνυμα στο bot και πάτα «Εντοπισμός chat».", fatal=True, code=code)
        if code == 403:
            raise TelegramError(f"Το bot δεν έχει δικαίωμα να γράψει εκεί ({description}). Άνοιξε το bot στο Telegram και πάτα Start.", fatal=True, code=code)
        if code == 429:
            self.throttled += 1
            raise TelegramError("Το Telegram ζητά να περιμένουμε (πολλά αιτήματα).", retry_after=float(retry_after or 5), code=code)
        if code == 409:
            raise TelegramError("Κάτι άλλο διαβάζει ήδη τα μηνύματα του bot (409). Απενεργοποίησε προσωρινά «Δέχεται εντολές» και ξαναδοκίμασε.", fatal=True, code=code)
        if code == 413:
            raise TelegramError("Το Telegram απέρριψε το αρχείο: είναι πολύ μεγάλο.", fatal=True, code=code)
        if code >= 500:
            raise TelegramError(f"Πρόβλημα στο Telegram ({code}).", code=code)
        raise TelegramError(f"Σφάλμα Telegram {code}: {description}", fatal=code in (400, 404), code=code)

    def _network_error(self, error: Exception) -> TelegramError:
        if isinstance(error, requests.exceptions.Timeout):
            return TelegramError("Λήξη χρόνου: το Telegram δεν απάντησε.")
        return TelegramError(f"Δεν υπάρχει σύνδεση με το Telegram ({self.scrub(type(error).__name__)}). Έλεγξε το internet.")

    # ---------- calls ----------
    def call(self, method: str, params: Optional[dict] = None, timeout: Optional[tuple[float, float]] = None, attempts: int = 3) -> dict:
        last: Optional[TelegramError] = None
        for attempt in range(attempts):
            try:
                response = self._post(self._url(method), json=params or {}, timeout=timeout or self._timeout)
                return self._interpret(response)
            except requests.exceptions.RequestException as error:
                last = self._network_error(error)
            except TelegramError as error:
                if error.fatal:
                    raise
                last = error
            if attempt < attempts - 1:
                self._sleep(min(last.retry_after or 2 * (attempt + 1), 60))
        assert last is not None
        raise last

    def get_me(self) -> dict:
        return self.call("getMe")["result"]

    def send_message(self, text: str, silent: bool = False) -> Optional[int]:
        params: dict = {"chat_id": self.chat_id, "text": text[:4000]}
        if silent:
            params["disable_notification"] = True
        return (self.call("sendMessage", params).get("result") or {}).get("message_id")

    def edit_message(self, message_id: int, text: str) -> None:
        self.call("editMessageText", {"chat_id": self.chat_id, "message_id": message_id, "text": text[:4000]}, attempts=2)

    def get_updates(self, offset: Optional[int] = None, timeout: int = 0) -> list[dict]:
        params: dict = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            params["offset"] = offset
        data = self.call("getUpdates", params, timeout=(15, timeout + 20), attempts=1)
        return data.get("result", [])

    def discover_chats(self) -> list[dict]:
        """Chats that wrote to the bot recently. This is how you find your Chat ID without any other tool."""
        seen: dict[int, dict] = {}
        for update in self.get_updates(timeout=0):
            chat = (update.get("message") or {}).get("chat")
            if chat and chat.get("id") is not None:
                name = chat.get("title") or " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x) or chat.get("username") or str(chat["id"])
                seen[chat["id"]] = {"id": chat["id"], "name": name, "type": chat.get("type", "")}
        return list(seen.values())

    def send_document(self, path: Path, caption: str = "", filename: Optional[str] = None, progress: Progress = None, attempts: int = 4,
                      offset: int = 0, length: Optional[int] = None, silent: bool = False, reply_to: Optional[int] = None) -> dict:
        path = Path(path)
        last: Optional[TelegramError] = None
        fields = {"chat_id": self.chat_id, "caption": caption[:1000]}
        if silent:
            fields["disable_notification"] = "true"
        if reply_to:
            fields["reply_to_message_id"] = str(reply_to)
            fields["allow_sending_without_reply"] = "true"
        for attempt in range(attempts):
            stream = MultipartStream(fields, "document", path, filename or path.name, progress, offset, length, self.limiter)
            try:
                response = self._post(
                    self._url("sendDocument"), data=stream, headers={"Content-Type": stream.content_type}, timeout=self._timeout)
                return self._interpret(response)["result"]
            except requests.exceptions.RequestException as error:
                last = self._network_error(error)
            except TelegramError as error:
                if error.fatal:
                    raise
                last = error
            finally:
                stream.close()
            if attempt < attempts - 1:
                self._sleep(min(last.retry_after or 3 * (attempt + 1), 60))
        assert last is not None
        raise last
