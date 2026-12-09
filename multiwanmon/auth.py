"""Admin password hashing and in-memory sessions."""

import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass, field

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1
SESSION_TTL = 30 * 86400      # signed-in sessions
ANONYMOUS_TTL = 3600          # sessions that only carry a CSRF token
MAX_SESSIONS = 1000


def hash_password(password: str) -> dict:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt,
                            n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    return {"algo": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P,
            "salt": salt.hex(), "hash": digest.hex()}


def verify_password(password: str, record: dict) -> bool:
    digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(record["salt"]),
                            n=record["n"], r=record["r"], p=record["p"], dklen=32)
    return hmac.compare_digest(digest.hex(), record["hash"])


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


@dataclass
class Session:
    token: str
    csrf: str
    authed: bool
    expires: float
    flash: dict = field(default_factory=dict)   # one-shot data for the next page shown
    notes: dict = field(default_factory=dict)   # data kept while the session lasts

    def pop_flash(self) -> dict:
        flash, self.flash = self.flash, {}
        return flash


class Sessions:
    """Sessions live in memory: restarting the service signs everyone out."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, Session] = {}

    def get(self, token: str | None) -> Session | None:
        with self._lock:
            session = self._items.get(token or "")
            if session and session.expires < time.time():
                del self._items[session.token]
                return None
            return session

    def create(self, authed: bool = False) -> Session:
        now = time.time()
        session = Session(token=secrets.token_urlsafe(32), csrf=secrets.token_urlsafe(32),
                          authed=authed, expires=now + (SESSION_TTL if authed else ANONYMOUS_TTL))
        with self._lock:
            for token in [t for t, s in self._items.items() if s.expires < now]:
                del self._items[token]
            while len(self._items) >= MAX_SESSIONS:
                oldest = min(self._items.values(), key=lambda s: (s.authed, s.expires))
                del self._items[oldest.token]
            self._items[session.token] = session
        return session

    def drop(self, token: str) -> None:
        with self._lock:
            self._items.pop(token, None)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
