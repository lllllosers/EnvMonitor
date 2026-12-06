from contextlib import contextmanager
from threading import Lock
from time import monotonic

from fastapi import HTTPException


class LoginLimits:
    """One limiter per running Web instance. Reserve capacity before checking a password."""

    def __init__(self, *, clock=monotonic, maximum=4096, cooldown=60):
        self.clock = clock
        self.maximum = maximum
        self.cooldown = cooldown
        self.lock = Lock()
        self.failures = {}
        self.pending = {}

    @contextmanager
    def attempt(self, source: str, account: str):
        limits = ((('source', source), 12), (('account', account), 6))
        with self.lock:
            now = self.clock()
            for key, (expires, _) in tuple(self.failures.items()):
                if expires <= now:
                    del self.failures[key]
            keys = self.failures.keys() | self.pending.keys() | {key for key, _ in limits}
            if len(keys) > self.maximum or any(
                self.failures.get(key, (0, 0))[1] + self.pending.get(key, 0) >= limit
                for key, limit in limits
            ):
                raise HTTPException(429, '尝试次数过多，请稍后再登录。',
                                    headers={'Retry-After': str(self.cooldown)})
            for key, _ in limits:
                self.pending[key] = self.pending.get(key, 0) + 1
        try:
            yield
        except HTTPException as exc:
            if exc.status_code == 401:
                with self.lock:
                    now = self.clock()
                    for key, limit in limits:
                        expires, count = self.failures.get(key, (0, 0))
                        count = count + 1 if expires > now else 1
                        if expires <= now or count == limit:
                            expires = now + self.cooldown
                        self.failures[key] = expires, count
            raise
        finally:
            with self.lock:
                for key, _ in limits:
                    self.pending[key] -= 1
                    if not self.pending[key]:
                        del self.pending[key]
