#!/usr/bin/env python3
"""Every cartridge mode through the platform's sandboxed cartridge runner.

The `render` lane runs a cartridge with `python -m pliego.cartridge`, the kernel's own runner.
Pliego serves cartridges through `apps/api/services/engine/pliego_runner.py`, which adds a sandbox:
an import allowlist, and a refusal of any kernel callable whose name says it touches files. A
cartridge can pass the first and fail the second (overlay-card did, calling `pliego.stock.load_card`),
and the platform then cannot build its image. This lane runs each mode of each cartridge the way the
platform does, with default parameters and no export formats.

Read-proof: prints how many cartridges and modes it ran and how many failed. Zero cartridges fails.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

NOT_CARTRIDGES = {".git", ".github", "docs", "scripts"}


def modes(root: Path) -> list[tuple[str, str, Path]]:
    """(slug, mode id, script) for every mode of every cartridge, as Pliego's manifest loader reads
    them: no `modes` means one mode `default`, and a mode with no `script_file` runs `main.py`."""
    found: list[tuple[str, str, Path]] = []
    for d in sorted(p for p in root.iterdir() if p.is_dir() and p.name not in NOT_CARTRIDGES
                    and not p.name.startswith(".") and (p / "project.json").is_file()):
        manifest = json.loads((d / "project.json").read_text(encoding="utf-8"))
        raw = manifest.get("modes") or [{"id": "default", "script_file": "main.py"}]
        for mode in raw:
            found.append((d.name, str(mode.get("id")), d / str(mode.get("script_file", "main.py"))))
    return found


def run_mode(runner: Path, materials: Path, kernel_src: Path | None, slug: str, mode: str,
             script: Path, timeout: float) -> str | None:
    """None when the mode ran clean, else one line saying why it did not."""
    with tempfile.TemporaryDirectory(prefix="sandbox-") as tmp:
        out = Path(tmp) / "out"
        out.mkdir()
        cmd = [sys.executable, "-I", "-B", str(runner.resolve()), str(script.resolve()), str(out),
               "--params", "{}", "--formats", "", "--cartridge", slug, "--mode", mode,
               "--timeout", str(timeout), "--materials", str(materials.resolve())]
        if kernel_src is not None:
            cmd += ["--kernel-path", str(kernel_src.resolve())]
        try:
            # The runner enforces `timeout` itself as a CPU limit; the wall clock gets a margin.
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 60, cwd=tmp,
                                  env={"PATH": "/usr/bin:/bin", "HOME": tmp})
        except subprocess.TimeoutExpired:
            return f"timed out after {timeout + 60:.0f} s"
        if proc.returncode == 0:
            return None
        report = out / "report.json"
        if report.is_file():
            issues = json.loads(report.read_text(encoding="utf-8")).get("issues") or []
            detail = "; ".join(f"{i.get('kind')}: {i.get('detail')}" for i in issues)
            if detail:
                return detail
        return (proc.stderr.strip().splitlines() or [f"exit {proc.returncode}"])[-1]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument("--runner", type=Path, required=True, help="Pliego's pliego_runner.py")
    ap.add_argument("--materials", type=Path, required=True, help="Pliego's materials/")
    ap.add_argument("--kernel-src", type=Path, default=None, help="Pliego's packages/kernel/src")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--timeout", type=float, default=180.0,
                    help="seconds per mode; 180 is the platform's build-time render limit")
    args = ap.parse_args(argv)
    for label, path in (("runner", args.runner), ("materials", args.materials)):
        if not path.exists():
            print(f"sandbox: FAIL {label} missing at {path}")
            return 1
    todo = modes(args.root)
    cartridges = len({slug for slug, _mode, _script in todo})
    if cartridges == 0:
        print("sandbox: FAIL cartridges=0 (nothing to run)")
        return 1
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        results = list(pool.map(
            lambda t: run_mode(args.runner, args.materials, args.kernel_src, *t, args.timeout), todo))
    failed = 0
    for (slug, mode, _script), problem in zip(todo, results):
        if problem is not None:
            failed += 1
            print(f"  FAIL {slug}/{mode}: {problem}")
    print(f"sandbox: cartridges={cartridges} modes={len(todo)} failed={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
