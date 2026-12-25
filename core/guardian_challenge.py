"""Short-lived, bounded, single-use WebAuthn challenges."""
import secrets
import threading
import time


class Challenges:
    def __init__(self, ttl=90, limit=64, clock=time.monotonic):
        self.ttl, self.limit, self.clock = ttl, limit, clock
        self.entries = {}
        self.lock = threading.Lock()

    def issue(self, kind, binding, challenge):
        with self.lock:
            now = self.clock()
            self.entries = {k:v for k,v in self.entries.items() if v[0] > now}
            if len(self.entries) >= self.limit:
                raise ValueError('Too many pending verification requests. Try again shortly.')
            token = secrets.token_urlsafe(32)
            self.entries[token] = (now+self.ttl, kind, binding, challenge)
            return token

    def consume(self, token, kind, binding):
        with self.lock:
            item = self.entries.pop(token, None)
        if not item or item[0] <= self.clock() or item[1:3] != (kind, binding):
            raise ValueError('Verification expired or invalid. Start again.')
        return item[3]
