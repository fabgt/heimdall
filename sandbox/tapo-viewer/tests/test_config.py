import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (sets sys.path)
import config


class EnvParsingTests(unittest.TestCase):
    def test_parse(self):
        text = "# c\n\nTAPO_HOST=1.2.3.4\nexport TAPO_USER='bob'\nTAPO_PASSWORD=\"p w\"\nX=a # note\nbad line\n"
        self.assertEqual(config.parse_env_text(text),
                         {"TAPO_HOST": "1.2.3.4", "TAPO_USER": "bob", "TAPO_PASSWORD": "p w", "X": "a"})

    def test_missing_file_is_empty(self):
        self.assertEqual(config.load_env_file(Path("/nonexistent/.env")), {})


class PrecedenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "fixture.env"
        self.path.write_text("TAPO_HOST=file-host\nTAPO_USER=file-user\nTAPO_PASSWORD=file-pass\n")

    def test_env_file_flag(self):
        c = config.load_config(["--env-file", str(self.path)], {})
        self.assertEqual((c.host, c.user, c.password, c.port, c.stream),
                         ("file-host", "file-user", "file-pass", 8080, "stream1"))

    def test_env_file_from_variable_and_real_env_wins(self):
        c = config.load_config([], {"TAPO_ENV_FILE": str(self.path), "TAPO_HOST": "real-host"})
        self.assertEqual(c.host, "real-host")
        self.assertEqual(c.user, "file-user")

    def test_cli_port_and_stream(self):
        c = config.load_config(["--env-file", str(self.path), "--port", "9000", "--stream", "stream2"], {})
        self.assertEqual((c.port, c.stream), (9000, "stream2"))

    def test_missing_and_no_bind_option(self):
        c = config.load_config(["--env-file", str(self.path / "nope")], {})
        self.assertEqual(c.missing(), list(config.KEYS))
        help_text = config.build_parser().format_help()
        self.assertNotIn("--host", help_text)
        self.assertNotIn("--bind", help_text)

    def test_repr_hides_password(self):
        c = config.Config("h", "u", "secretpw")
        self.assertNotIn("secretpw", repr(c))


class AliasTests(unittest.TestCase):
    def _file(self, *lines):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "fixture.env"
        path.write_text("".join(line + "\n" for line in lines))
        return str(path)

    def test_aliases_from_env_file(self):
        f = self._file("TAPO_CAM_IP=9.9.9.9", "TAPO_CAM_USER=cam-user", "TAPO_CAM_PASSWORD=cam-pass")
        c = config.load_config(["--env-file", f], {})
        self.assertEqual((c.host, c.user, c.password), ("9.9.9.9", "cam-user", "cam-pass"))
        self.assertTrue(c.configured)

    def test_aliases_from_environment(self):
        c = config.load_config(["--env-file", self._file()],
                               {"TAPO_CAM_IP": "8.8.8.8", "TAPO_CAM_USER": "eu", "TAPO_CAM_PASSWORD": "ep"})
        self.assertEqual((c.host, c.user, c.password), ("8.8.8.8", "eu", "ep"))

    def test_canonical_wins_in_same_source(self):
        f = self._file("TAPO_HOST=canon", "TAPO_CAM_IP=alias", "TAPO_CAM_USER=au",
                       "TAPO_USER=cu", "TAPO_CAM_PASSWORD=ap", "TAPO_PASSWORD=cp")
        c = config.load_config(["--env-file", f], {})
        self.assertEqual((c.host, c.user, c.password), ("canon", "cu", "cp"))
        c = config.load_config(["--env-file", self._file()],
                               {"TAPO_CAM_IP": "alias", "TAPO_HOST": "canon"})
        self.assertEqual(c.host, "canon")

    def test_real_env_beats_file_for_each_name(self):
        f = self._file("TAPO_HOST=file-host", "TAPO_CAM_USER=file-user")
        c = config.load_config(["--env-file", f], {"TAPO_CAM_IP": "env-host", "TAPO_USER": "env-user"})
        self.assertEqual((c.host, c.user), ("env-host", "env-user"))

    def test_alias_password_is_redacted(self):
        f = self._file("TAPO_CAM_IP=h", "TAPO_CAM_USER=bob", "TAPO_CAM_PASSWORD=al!as pw")
        c = config.load_config(["--env-file", f], {})
        self.assertNotIn("al!as", c.redact(c.rtsp_url()))
        self.assertNotIn("al!as pw", c.redact("pw is al!as pw"))
        self.assertNotIn("al!as", repr(c))


class RedactionTests(unittest.TestCase):
    def test_url_credentials(self):
        self.assertEqual(config.redact("open rtsp://bob:pw@1.2.3.4:554/stream1 failed"),
                         "open rtsp://***@1.2.3.4:554/stream1 failed")

    def test_secret_strings(self):
        c = config.Config("h", "bob", "p@ss w/d")
        url = c.rtsp_url()
        self.assertNotIn("p@ss", c.redact(url))
        self.assertNotIn("p%40ss", c.redact(url))
        self.assertNotIn("p@ss w/d", c.redact("password is p@ss w/d"))
        self.assertNotIn("bob", c.redact(f"error for {url}"))


if __name__ == "__main__":
    unittest.main()
