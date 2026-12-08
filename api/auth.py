"""In-memory single-user sessions for the local workspace."""

import hashlib
import hmac
import secrets
import threading
import time
from typing import Dict, Optional

SESSION_SECONDS = 8 * 60 * 60
MAX_ATTEMPTS = 8
ATTEMPT_WINDOW_SECONDS = 60


class LoginRateLimitError(Exception):
    pass


class LocalAuth:
    def __init__(self, password: str) -> None:
        if len(password) < 12:
            raise ValueError("BACKTEST_APP_PASSWORD must be at least 12 characters")
        self._password = password.encode("utf-8")
        self._sessions: Dict[bytes, float] = {}
        self._attempts = []
        self._lock = threading.Lock()

    def login(self, password: str) -> Optional[str]:
        with self._lock:
            now = time.monotonic()
            self._attempts = [
                attempt for attempt in self._attempts if now - attempt < ATTEMPT_WINDOW_SECONDS
            ]
            if len(self._attempts) >= MAX_ATTEMPTS:
                raise LoginRateLimitError("Too many login attempts; try again later")
            if not hmac.compare_digest(self._password, password.encode("utf-8")):
                self._attempts.append(now)
                return None
            self._attempts.clear()
            token = secrets.token_urlsafe(32)
            self._sessions = {key: expiry for key, expiry in self._sessions.items() if expiry > now}
            self._sessions[self._digest(token)] = now + SESSION_SECONDS
            return token

    def authenticated(self, token: str) -> bool:
        with self._lock:
            key = self._digest(token)
            expiry = self._sessions.get(key)
            if expiry is None:
                return False
            if expiry <= time.monotonic():
                del self._sessions[key]
                return False
            return True

    def logout(self, token: str) -> None:
        with self._lock:
            self._sessions.pop(self._digest(token), None)

    @staticmethod
    def _digest(token: str) -> bytes:
        return hashlib.sha256(token.encode("utf-8")).digest()
