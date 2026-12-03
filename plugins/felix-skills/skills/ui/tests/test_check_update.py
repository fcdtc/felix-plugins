"""Legacy update entry points must never replace the plugin-managed ui skill."""

import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check_update.py"
LAUNCHER = SCRIPT.with_suffix(".sh")
SPEC = importlib.util.spec_from_file_location("check_update", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
UPDATER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(UPDATER)


class CheckUpdateTest(unittest.TestCase):
    def test_main_only_prints_plugin_update_notice(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("network")), \
             mock.patch("subprocess.run", side_effect=AssertionError("installer")), \
             mock.patch.object(Path, "write_text", side_effect=AssertionError("write")), \
             mock.patch.object(sys, "stdout", io.StringIO()) as output:
            self.assertEqual(UPDATER.main(), 0)
            self.assertEqual(output.getvalue(), UPDATER.MESSAGE + "\n")

    def test_python_entry_point_ignores_legacy_update_flag(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            sentinel = folder / "SKILL.md"
            sentinel.write_text("original", encoding="utf-8")
            before = sentinel.read_bytes()
            env = dict(os.environ, HOME=directory, XDG_STATE_HOME=directory,
                       XDG_CONFIG_HOME=directory, OIL_API="http://127.0.0.1:9")
            for flags in ([], ["--update"]):
                result = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), *flags],
                                        cwd=folder, env=env, capture_output=True,
                                        text=True, encoding="utf-8", timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, UPDATER.MESSAGE + "\n")
                self.assertEqual(result.stderr, "")
                self.assertEqual(sentinel.read_bytes(), before)
                self.assertEqual(sorted(path.name for path in folder.iterdir()), ["SKILL.md"])

    @unittest.skipUnless(shutil.which("sh"), "POSIX shell unavailable")
    def test_shell_entry_point_needs_no_python_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([shutil.which("sh"), str(LAUNCHER), "--update"],
                                    cwd=directory, env=dict(os.environ, PATH=""),
                                    capture_output=True, text=True, encoding="utf-8", timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, UPDATER.MESSAGE + "\n")
            self.assertEqual(result.stderr, "")
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
