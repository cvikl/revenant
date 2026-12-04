import os
import tempfile
import unittest
from unittest import mock

from server import gemini
from server.gemini import GeminiReader, load_key

FAKE = "AIzaFAKEfakeFAKEfake0000000000000"
OTHER = "AIzaOTHERotherOTHER00000000000000"


class KeyLoadingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, text, name="key"):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def load(self, **env):
        with mock.patch.dict(os.environ, env, clear=True):
            return load_key()

    def test_nothing_configured_means_no_key(self):
        self.assertEqual(self.load(), (None, None, None))

    def test_environment_variables_still_work(self):
        self.assertEqual(self.load(GEMINI_API_KEY=FAKE)[:2], (FAKE, "environment"))
        self.assertEqual(self.load(GOOGLE_API_KEY=OTHER)[:2], (OTHER, "environment"))

    def test_file_is_read_only_when_opted_in(self):
        self.write(FAKE + "\n", ".env")
        cwd = os.getcwd()
        try:
            os.chdir(self.tmp.name)
            self.assertEqual(self.load(), (None, None, None))
        finally:
            os.chdir(cwd)

    def test_bare_key_file(self):
        path = self.write("  " + FAKE + "\n\n")
        self.assertEqual(self.load(GEMINI_API_KEY_FILE=path)[:2], (FAKE, "file"))

    def test_named_key_file_ignores_other_names_and_comments(self):
        path = self.write("# note\nOTHER_SECRET=zzz\nexport GEMINI_API_KEY=\"%s\"\n" % FAKE)
        self.assertEqual(self.load(GEMINI_API_KEY_FILE=path)[:2], (FAKE, "file"))

    def test_file_replaces_environment_keys(self):
        path = self.write(FAKE)
        key, source, _ = self.load(GEMINI_API_KEY_FILE=path, GEMINI_API_KEY=OTHER)
        self.assertEqual((key, source), (FAKE, "file"))

    def test_bad_file_gives_no_key_and_does_not_fall_back_to_the_environment(self):
        cases = {
            "missing": os.path.join(self.tmp.name, "absent"),
            "directory": self.tmp.name,
            "empty": self.write("", "empty"),
            "two keys": self.write("GEMINI_API_KEY=%s\nGOOGLE_API_KEY=%s\n" % (FAKE, OTHER), "two"),
            "spaces": self.write("not a key at all", "spaces"),
            "too large": self.write("A" * 5000, "large"),
            "binary": None,
        }
        with open(os.path.join(self.tmp.name, "bin"), "wb") as fh:
            fh.write(b"\xff\xfe\x00\x01" * 8)
        cases["binary"] = os.path.join(self.tmp.name, "bin")
        for label, path in cases.items():
            key, source, note = self.load(GEMINI_API_KEY_FILE=path, GEMINI_API_KEY=OTHER)
            self.assertEqual((key, source), (None, None), label)
            self.assertIn("GEMINI_API_KEY_FILE", note, label)
            self.assertNotIn(OTHER, note)
            self.assertNotIn(self.tmp.name, note, label)

    def test_status_reports_source_and_problem_but_never_key_or_path(self):
        path = self.write(FAKE)
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY_FILE": path}, clear=True):
            ok = GeminiReader(model="m").status()
        self.assertEqual((ok["configured"], ok["credential_source"]), (True, "file"))
        bad = os.path.join(self.tmp.name, "absent")
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY_FILE": bad}, clear=True):
            broken = GeminiReader(model="m").status()
        self.assertFalse(broken["configured"])
        self.assertIn("could not be opened", broken["credential_problem"])
        for status in (ok, broken):
            text = repr(status)
            self.assertNotIn(FAKE, text)
            self.assertNotIn(self.tmp.name, text)

    def test_key_is_read_again_on_each_call_so_rotation_works(self):
        path = self.write(FAKE)
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY_FILE": path}, clear=True):
            self.assertEqual(load_key()[0], FAKE)
            self.write(OTHER)
            self.assertEqual(load_key()[0], OTHER)

    def test_reader_uses_the_file_key_and_errors_do_not_echo_it(self):
        path = self.write(FAKE)
        seen = []
        def transport(key, body):
            seen.append(key)
            raise RuntimeError("boom " + key)
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY_FILE": path}, clear=True):
            reading = GeminiReader(model="m", transport=transport).read(b"png")
        self.assertEqual(seen, [FAKE])
        self.assertEqual(reading["state"], "unresolved")
        self.assertNotIn(FAKE, repr(reading))

    def test_server_does_not_load_any_research_script(self):
        self.assertFalse(hasattr(gemini, "_load_probe"))
        self.assertFalse(hasattr(gemini, "PROBE_PATH"))


if __name__ == "__main__":
    unittest.main()
