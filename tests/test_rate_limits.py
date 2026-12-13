"""`aos statusline` must work through the installed `aos` entrypoint (cli.main), not only `python -m`."""
import io
import json
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from dass_aos.cli import main
from dass_aos.rate_limits import load_rate_limits


class TestStatuslineCli(unittest.TestCase):
    def test_cli_statusline_persists_limits_and_prints_line(self):
        payload = json.dumps({
            "model": {"display_name": "Opus"},
            "rate_limits": {"five_hour": {"used_percentage": 40, "resets_at": time.time() + 3600}},
        }).encode()
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            (home / ".claude").mkdir()
            stdin = mock.Mock(buffer=io.BytesIO(payload))
            out = io.StringIO()
            with mock.patch("dass_aos.rate_limits.Path.home", return_value=home), \
                 mock.patch("sys.stdin", stdin), redirect_stdout(out):
                rc = main(["statusline"])
            self.assertEqual(rc, 0)
            self.assertTrue(out.getvalue().startswith("[Opus] · 5h 40%"), out.getvalue())
            self.assertEqual(round(load_rate_limits(home / ".claude")["five_hour"][0]), 40)


if __name__ == "__main__":
    unittest.main()
