import threading
import time


class Limiter:
    def __init__(self, cooldowns, max_model_calls, max_concurrent_model=2, clock=time.monotonic):
        self.cooldowns = dict(cooldowns)
        self.max_model_calls = max_model_calls
        self.model_calls = 0
        self.model_slots = threading.BoundedSemaphore(max_concurrent_model)
        self.max_concurrent_model = max_concurrent_model
        self.last = {}
        self.lock = threading.Lock()
        self.clock = clock

    def check(self, client, kind):
        wait = self.cooldowns.get(kind, 0)
        now = self.clock()
        with self.lock:
            prev = self.last.get((client, kind))
            if prev is not None and now - prev < wait:
                return False, round(wait - (now - prev), 1)
            if len(self.last) > 5000:
                self.last = {k: v for k, v in self.last.items() if now - v < 600}
            self.last[(client, kind)] = now
        return True, 0

    def reserve_model_call(self):
        with self.lock:
            if self.model_calls >= self.max_model_calls:
                return "cap"
            if not self.model_slots.acquire(blocking=False):
                return "busy"
            self.model_calls += 1
        return None

    def release_model_call(self):
        self.model_slots.release()

    def snapshot(self):
        with self.lock:
            return {
                "calls_used": self.model_calls,
                "calls_cap": self.max_model_calls,
                "calls_remaining": max(0, self.max_model_calls - self.model_calls),
                "max_concurrent": self.max_concurrent_model,
                "model_cooldown_seconds": self.cooldowns.get("model", 0),
            }
