import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from server import contract
from server.app import App, build_server
from server.limits import ClientResolver, ConfigError, Limiter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NILES = {"source": "seed", "location_id": "niles", "objectid": 34214}


class ResolverTests(unittest.TestCase):
    def test_forwarded_header_is_ignored_without_configured_proxies(self):
        r = ClientResolver()
        self.assertEqual(r.resolve("10.0.0.5", ["203.0.113.9"]), "10.0.0.5")

    def test_forwarded_header_is_ignored_from_an_unlisted_peer(self):
        r = ClientResolver(["10.0.0.5"])
        self.assertEqual(r.resolve("198.51.100.7", ["203.0.113.9"]), "198.51.100.7")

    def test_trusted_peer_gives_the_address_it_appended(self):
        r = ClientResolver(["10.0.0.5"])
        self.assertEqual(r.resolve("10.0.0.5", ["203.0.113.9"]), "203.0.113.9")

    def test_client_supplied_left_entries_cannot_pick_the_key(self):
        r = ClientResolver(["10.0.0.5"])
        self.assertEqual(r.resolve("10.0.0.5", ["1.2.3.4, 203.0.113.9"]), "203.0.113.9")
        self.assertEqual(r.resolve("10.0.0.5", ["1.2.3.4", "203.0.113.9"]), "203.0.113.9")

    def test_chain_of_trusted_proxies_is_skipped_from_the_right(self):
        r = ClientResolver(["10.0.0.0/24", "192.168.1.1"])
        self.assertEqual(r.resolve("10.0.0.5", ["203.0.113.9, 192.168.1.1, 10.0.0.7"]), "203.0.113.9")

    def test_missing_empty_or_garbage_header_falls_back_to_the_proxy_peer(self):
        r = ClientResolver(["10.0.0.5"])
        self.assertEqual(r.resolve("10.0.0.5", None), "10.0.0.5")
        self.assertEqual(r.resolve("10.0.0.5", [""]), "10.0.0.5")
        self.assertEqual(r.resolve("10.0.0.5", ["not-an-ip"]), "10.0.0.5")
        self.assertEqual(r.resolve("10.0.0.5", ["203.0.113.9, junk, 10.0.0.5"]), "10.0.0.5")

    def test_ports_and_brackets_are_stripped(self):
        r = ClientResolver(["10.0.0.5"])
        self.assertEqual(r.resolve("10.0.0.5", ["203.0.113.9:5555"]), "203.0.113.9")
        self.assertEqual(r.resolve("10.0.0.5", ["[2001:db8::1]:443"]), "2001:db8::/64")

    def test_ipv6_clients_share_a_key_per_64(self):
        r = ClientResolver()
        self.assertEqual(r.resolve("2001:db8:0:1::5"), r.resolve("2001:db8:0:1:ffff::9"))
        self.assertNotEqual(r.resolve("2001:db8:0:1::5"), r.resolve("2001:db8:0:2::5"))

    def test_ipv4_mapped_peer_matches_its_ipv4_proxy_entry(self):
        r = ClientResolver(["10.0.0.5"])
        self.assertEqual(r.resolve("::ffff:10.0.0.5", ["203.0.113.9"]), "203.0.113.9")

    def test_unparseable_peer_gets_one_shared_key(self):
        self.assertEqual(ClientResolver(["10.0.0.5"]).resolve("", ["203.0.113.9"]), "unknown")

    def test_bad_configuration_is_rejected(self):
        for bad in ("proxy.example", "10.0.0.0/33", "0.0.0.0/0", "::/0"):
            with self.assertRaises(ConfigError, msg=bad):
                ClientResolver([bad])


class ReadingReader:
    def status(self):
        return {"configured": True, "credential_source": "environment", "model": "m",
                "provider": "t", "prompt_version": "t"}

    def read(self, png):
        out = contract.interpret(json.dumps({"detections": []}), "STOP")
        return dict(out, origin="live", model="m", prompt_version="t", read_utc="2026-12-04T00:00:00Z",
                    elapsed_seconds=0.1, finish_reason="STOP", usage=None)


class CooldownOverHttpTests(unittest.TestCase):
    def serve(self, trusted):
        self.tmp = tempfile.TemporaryDirectory()
        limiter = Limiter({"model": 60, "crop": 0, "coverage": 0, "geocode": 0}, 100)
        app = App(os.path.join(ROOT, "dist"), os.path.join(ROOT, "seed"), self.tmp.name,
                  reader=ReadingReader(), limiter=limiter, trusted_proxies=trusted)
        self.srv = build_server("127.0.0.1", 0, app)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def reread(self, forwarded):
        r = urllib.request.Request("http://127.0.0.1:%d/api/reread" % self.srv.server_address[1],
                                   data=json.dumps(NILES).encode(), method="POST",
                                   headers={"Content-Type": "application/json", "X-Forwarded-For": forwarded})
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_spoofed_header_does_not_evade_the_cooldown_when_no_proxy_is_trusted(self):
        self.serve([])
        self.assertEqual(self.reread("198.51.100.1"), 200)
        self.assertEqual(self.reread("198.51.100.2"), 429)

    def test_configured_proxy_gives_each_forwarded_client_its_own_cooldown(self):
        self.serve(["127.0.0.1"])
        self.assertEqual(self.reread("198.51.100.1"), 200)
        self.assertEqual(self.reread("198.51.100.2"), 200)
        self.assertEqual(self.reread("198.51.100.1"), 429)
        self.assertEqual(self.reread("1.1.1.1, 198.51.100.1"), 429)


if __name__ == "__main__":
    unittest.main()
