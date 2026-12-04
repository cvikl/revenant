import datetime
import ipaddress
import json
import os
import tempfile
import threading
import time

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX platforms
    fcntl = None

BUDGET_VERSION = 1


class ConfigError(ValueError):
    """Raised at startup for settings that cannot be honoured safely."""


class BudgetError(Exception):
    """The persistent call budget cannot be read or written."""


class ClientResolver:
    """Maps a connection to a cooldown key.

    X-Forwarded-For is honoured only when the TCP peer is one of the explicitly
    configured proxies. Otherwise the peer address is the key, so clients behind
    an unconfigured proxy share one cooldown. IPv6 clients are keyed by /64.
    """

    def __init__(self, trusted=()):
        nets = []
        for item in trusted:
            item = str(item).strip()
            if not item:
                continue
            try:
                net = ipaddress.ip_network(item, strict=False)
            except ValueError:
                raise ConfigError("trusted proxy %r is not an IP address or CIDR" % item)
            if net.prefixlen == 0:
                raise ConfigError("trusted proxy %r would trust every peer" % item)
            nets.append(net)
        self.networks = tuple(nets)

    @staticmethod
    def _parse(text):
        text = text.strip()
        if text.startswith("[") and "]" in text:
            text = text[1:text.index("]")]
        elif text.count(":") == 1 and "." in text:
            text = text.split(":", 1)[0]
        try:
            addr = ipaddress.ip_address(text)
        except ValueError:
            return None
        if addr.version == 6 and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        return addr

    def _trusted(self, addr):
        return any(addr.version == n.version and addr in n for n in self.networks)

    @staticmethod
    def _key(addr):
        if addr.version == 6:
            return str(ipaddress.ip_network((int(addr) >> 64 << 64, 64)))
        return str(addr)

    def resolve(self, peer, forwarded_for=None):
        addr = self._parse(peer or "")
        if addr is None:
            return "unknown"
        if not self.networks or not self._trusted(addr):
            return self._key(addr)
        entries = [e for e in ",".join(forwarded_for or []).split(",") if e.strip()]
        for raw in reversed(entries):
            hop = self._parse(raw)
            if hop is None:
                break
            if not self._trusted(hop):
                return self._key(hop)
        return self._key(addr)


class BudgetStore:
    """Lifetime call counter in one small JSON file.

    Every change is written to a temporary file, fsynced and renamed over the
    budget file while holding an exclusive flock on a sidecar lock file, so
    separate processes share one count. A missing file means zero calls used.
    An unreadable or invalid file is never overwritten.
    """

    def __init__(self, path):
        if fcntl is None:
            raise ConfigError("a persistent call budget needs POSIX file locking")
        self.path = os.path.abspath(path)
        self.lock_path = self.path + ".lock"
        parent = os.path.dirname(self.path)
        try:
            os.makedirs(parent, exist_ok=True)
        except OSError as e:
            raise ConfigError("budget directory is not usable: %s" % type(e).__name__)
        try:
            self.read()
            with self._flock(shared=False):
                pass
        except BudgetError as e:
            raise ConfigError("call budget cannot be used: %s" % e)

    def _flock(self, shared):
        store = self

        class _Guard:
            def __enter__(self):
                self.fd = None
                try:
                    self.fd = os.open(store.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
                    fcntl.flock(self.fd, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
                except OSError as e:
                    if self.fd is not None:
                        os.close(self.fd)
                    raise BudgetError("lock failed (%s)" % type(e).__name__)
                return self

            def __exit__(self, *exc):
                os.close(self.fd)
                return False

        return _Guard()

    def _read_unlocked(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                raw = fh.read(4096)
        except FileNotFoundError:
            return 0
        except OSError as e:
            raise BudgetError("read failed (%s)" % type(e).__name__)
        try:
            data = json.loads(raw)
        except ValueError:
            raise BudgetError("budget file is not valid JSON")
        used = data.get("used") if isinstance(data, dict) else None
        if (not isinstance(data, dict) or data.get("version") != BUDGET_VERSION
                or not isinstance(used, int) or isinstance(used, bool) or used < 0):
            raise BudgetError("budget file has an unsupported shape")
        return used

    def read(self):
        with self._flock(shared=True):
            return self._read_unlocked()

    def _write_unlocked(self, used):
        payload = {"version": BUDGET_VERSION, "used": used,
                   "updated_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        parent = os.path.dirname(self.path)
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(prefix=".budget-", dir=parent)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
            tmp = None
            dfd = os.open(parent, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError as e:
            raise BudgetError("write failed (%s)" % type(e).__name__)
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def try_take(self, cap, before_commit=None):
        """Increment the count if it is below cap. Returns None, or the refusal reason.

        before_commit runs after the cap check and before the write; if it returns
        a reason string, nothing is written and that reason is returned.
        """
        with self._flock(shared=False):
            used = self._read_unlocked()
            if used >= cap:
                return "cap"
            if before_commit is not None:
                reason = before_commit()
                if reason:
                    return reason
            self._write_unlocked(used + 1)
            return None


class Limiter:
    """Per-client cooldowns and a lifetime model-call cap.

    A call is counted when it is reserved, before the provider is contacted, and
    is not refunded if the call fails. With a budget path the count survives
    restarts and is shared by processes using the same file. Without one, the
    count lives in process memory and snapshot() says so.
    """

    def __init__(self, cooldowns, max_model_calls, max_concurrent_model=2, clock=time.monotonic,
                 budget_path=None):
        self.cooldowns = dict(cooldowns)
        self.max_model_calls = max(0, int(max_model_calls))
        self.model_calls = 0
        self.model_slots = threading.BoundedSemaphore(max_concurrent_model)
        self.max_concurrent_model = max_concurrent_model
        self.last = {}
        self.lock = threading.Lock()
        self.clock = clock
        self.store = BudgetStore(budget_path) if budget_path else None

    def check(self, client, kind):
        wait = self.cooldowns.get(kind, 0)
        now = self.clock()
        with self.lock:
            prev = self.last.get((client, kind))
            if prev is not None and now - prev < wait:
                return False, round(wait - (now - prev), 1)
            if len(self.last) > 5000:
                horizon = max(max(self.cooldowns.values(), default=0), 1)
                self.last = {k: v for k, v in self.last.items() if now - v < horizon}
            self.last[(client, kind)] = now
        return True, 0

    def reserve_model_call(self):
        """Returns None when a call may proceed, else "cap", "busy" or "budget_unavailable"."""
        with self.lock:
            def take_slot():
                return None if self.model_slots.acquire(blocking=False) else "busy"

            if self.store is None:
                if self.model_calls >= self.max_model_calls:
                    return "cap"
                reason = take_slot()
                if reason:
                    return reason
                self.model_calls += 1
                return None
            slot = {"held": False}

            def before_commit():
                reason = take_slot()
                slot["held"] = reason is None
                return reason

            try:
                reason = self.store.try_take(self.max_model_calls, before_commit)
            except BudgetError:
                reason = "budget_unavailable"
            if reason and slot["held"]:
                self.model_slots.release()
            return reason

    def release_model_call(self):
        self.model_slots.release()

    def snapshot(self):
        with self.lock:
            used, error = self.model_calls, False
            if self.store is not None:
                try:
                    used = self.store.read()
                except BudgetError:
                    used, error = None, True
            remaining = 0 if used is None else max(0, self.max_model_calls - used)
            return {
                "calls_used": used,
                "calls_cap": self.max_model_calls,
                "calls_remaining": remaining,
                "budget_persistent": self.store is not None,
                "budget_available": not error,
                "max_concurrent": self.max_concurrent_model,
                "model_cooldown_seconds": self.cooldowns.get("model", 0),
            }
