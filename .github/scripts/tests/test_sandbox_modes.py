"""Run: python -m unittest discover -s .github/scripts/tests -v"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("sandbox_modes", Path(__file__).resolve().parents[1] / "sandbox_modes.py")
sandbox = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sandbox)

# Stands in for Pliego's runner: refuses a script that names a file loader, as the sandbox does.
FAKE_RUNNER = '''
import json, sys
from pathlib import Path
script, out = Path(sys.argv[1]), Path(sys.argv[2])
if "load_card" in script.read_text():
    (out / "report.json").write_text(json.dumps({"issues": [
        {"level": "error", "kind": "cartridge", "detail": "'load_card' touches files"}]}))
    sys.exit(1)
'''


class SandboxModesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="sandbox-modes-"))
        (self.root / "docs").mkdir()
        self.materials = self.root / ".materials"
        self.materials.mkdir()
        self.runner = self.root / ".runner.py"
        self.runner.write_text(FAKE_RUNNER)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def cartridge(self, slug: str, manifest: dict, sources: dict[str, str]) -> None:
        d = self.root / slug
        d.mkdir()
        (d / "project.json").write_text(json.dumps(manifest))
        for name, text in sources.items():
            (d / name).write_text(text)

    def run_lane(self) -> tuple[int, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = sandbox.main(["--root", str(self.root), "--runner", str(self.runner),
                                 "--materials", str(self.materials), "--jobs", "2"])
        return code, buf.getvalue()

    def test_modes_follow_the_platform_defaults(self) -> None:
        self.cartridge("no-modes", {}, {"main.py": ""})
        self.cartridge("two-modes", {"modes": [{"id": "a"}, {"id": "b", "script_file": "b.py"}]},
                       {"main.py": "", "b.py": ""})
        found = [(slug, mode, script.name) for slug, mode, script in sandbox.modes(self.root)]
        self.assertEqual(found, [("no-modes", "default", "main.py"), ("two-modes", "a", "main.py"),
                                 ("two-modes", "b", "b.py")])

    def test_clean_commons_passes_and_counts(self) -> None:
        self.cartridge("one", {}, {"main.py": "x = 1\n"})
        self.cartridge("two", {"modes": [{"id": "a"}, {"id": "b"}]}, {"main.py": "x = 2\n"})
        code, out = self.run_lane()
        self.assertEqual(code, 0, out)
        self.assertIn("sandbox: cartridges=2 modes=3 failed=0", out)

    def test_a_file_loader_fails_the_lane_and_names_the_mode(self) -> None:
        self.cartridge("clean", {}, {"main.py": "x = 1\n"})
        self.cartridge("loader", {"modes": [{"id": "overlay"}]},
                       {"main.py": "pliego.stock.load_card('kami')\n"})
        code, out = self.run_lane()
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL loader/overlay: cartridge: 'load_card' touches files", out)
        self.assertIn("sandbox: cartridges=2 modes=2 failed=1", out)

    def test_relative_paths_work_from_the_commons_root(self) -> None:
        """CI passes paths relative to the checkout, and each mode runs from its own temporary
        directory, so the lane must resolve them first."""
        self.cartridge("one", {}, {"main.py": "x = 1\n"})
        here = Path.cwd()
        os.chdir(self.root)
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = sandbox.main(["--runner", ".runner.py", "--materials", ".materials"])
        finally:
            os.chdir(here)
        self.assertEqual(code, 0, buf.getvalue())
        self.assertIn("sandbox: cartridges=1 modes=1 failed=0", buf.getvalue())

    def test_zero_cartridges_and_missing_inputs_fail(self) -> None:
        code, out = self.run_lane()
        self.assertEqual(code, 1)
        self.assertIn("cartridges=0", out)
        self.runner.unlink()
        code, out = self.run_lane()
        self.assertEqual(code, 1)
        self.assertIn("runner missing", out)


if __name__ == "__main__":
    unittest.main()
