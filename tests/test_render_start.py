"""Supervisor regression tests. No external database required."""
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from scripts.render_start import supervise


class SupervisorTests(unittest.TestCase):
    def test_unexpected_exit_is_failure(self):
        self.assertEqual(supervise([
            ("failed child", [sys.executable, "-c", "raise SystemExit(7)"], os.environ.copy()),
            ("sibling", [sys.executable, "-c", "import time; time.sleep(60)"], os.environ.copy()),
        ]), 1)

    @unittest.skipUnless(os.name == "posix", "POSIX host signal semantics")
    def test_shutdown_forwards_signal(self):
        with tempfile.TemporaryDirectory() as temp:
            flag = Path(temp) / "started"
            child = (
                "import signal, pathlib, time, sys;"
                "signal.signal(signal.SIGTERM, lambda *args: sys.exit(0));"
                f"pathlib.Path({str(flag)!r}).write_text('ready');"
                "time.sleep(60)"
            )
            code = (
                "from scripts.render_start import supervise; import sys,os;"
                f"raise SystemExit(supervise([('child',[sys.executable,'-c',{child!r}],os.environ.copy())]))"
            )
            process = subprocess.Popen([sys.executable, "-c", code])
            try:
                deadline = time.monotonic() + 5
                while not flag.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(flag.exists())
                process.send_signal(signal.SIGTERM)
                self.assertEqual(process.wait(timeout=10), 0)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    unittest.main()
