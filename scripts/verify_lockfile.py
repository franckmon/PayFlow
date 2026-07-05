#!/usr/bin/env python3
"""Verify requirements.lock and requirements-dev.lock match their inputs."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIP_TOOLS_CACHE_DIR = ROOT / ".pip-tools-cache"
LOCK_PAIRS = (
    ("requirements.txt", "requirements.lock"),
    ("requirements-dev.txt", "requirements-dev.lock"),
)

PACKAGE_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*(?:\[[^\]]+\])?)==([^\s\\]+)", re.MULTILINE)
PIP_TOOLS_VERSION = "7.5.3"
EXPECTED_PYTHON = (3, 12)


def _resolve_pip_compile() -> str:
    """Always use pip-compile from the active interpreter (matches CI python)."""
    return str(Path(sys.executable).with_name("pip-compile"))


def _read_expected_python() -> tuple[int, int] | None:
    version_file = ROOT / ".python-version"
    if not version_file.is_file():
        return None
    parts = version_file.read_text(encoding="utf-8").strip().split(".")
    if len(parts) < 2:
        return None
    return int(parts[0]), int(parts[1])


def _compile(input_file: str, output_file: Path, *, seed_lock: Path | None = None) -> None:
    import shutil

    if seed_lock is not None:
        shutil.copy2(seed_lock, output_file)

    compile_bin = _resolve_pip_compile()
    PIP_TOOLS_CACHE_DIR.mkdir(exist_ok=True)
    env = os.environ.copy()
    env["PIP_TOOLS_CACHE_DIR"] = str(PIP_TOOLS_CACHE_DIR)
    subprocess.run(
        [
            compile_bin,
            input_file,
            "-o",
            str(output_file),
            "--strip-extras",
            "--quiet",
        ],
        cwd=ROOT,
        check=True,
        env=env,
    )


def _pinned_packages(lock_text: str) -> dict[str, str]:
    packages: dict[str, str] = {}
    for match in PACKAGE_LINE.finditer(lock_text):
        name = match.group(1).split("[", 1)[0].lower()
        packages[name] = match.group(2)
    return packages


def main() -> int:
    errors: list[str] = []
    expected_python = _read_expected_python() or EXPECTED_PYTHON
    if sys.version_info[:2] != expected_python:
        errors.append(
            f"Python {expected_python[0]}.{expected_python[1]} required for lock verification "
            f"(current: {sys.version_info.major}.{sys.version_info.minor})",
        )

    try:
        version_proc = subprocess.run(
            [_resolve_pip_compile(), "--version"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        if PIP_TOOLS_VERSION not in version_proc.stdout:
            errors.append(
                f"pip-tools {PIP_TOOLS_VERSION} required "
                f"(current: {version_proc.stdout.strip()})",
            )
    except (subprocess.CalledProcessError, FileNotFoundError):
        errors.append(f"pip-tools {PIP_TOOLS_VERSION} is not installed for {sys.executable}")

    for input_name, lock_name in LOCK_PAIRS:
        input_path = ROOT / input_name
        lock_path = ROOT / lock_name
        if not lock_path.exists():
            errors.append(f"missing lockfile: {lock_name}")
            continue
        if not input_path.exists():
            errors.append(f"missing input file: {input_name}")
            continue
        with tempfile.TemporaryDirectory() as tmp:
            generated = Path(tmp) / lock_name
            _compile(input_name, generated, seed_lock=lock_path)
            expected = _pinned_packages(generated.read_text(encoding="utf-8"))
            actual = _pinned_packages(lock_path.read_text(encoding="utf-8"))
            if expected != actual:
                missing = set(expected) - set(actual)
                extra = set(actual) - set(expected)
                mismatched = {
                    name
                    for name in expected.keys() & actual.keys()
                    if expected[name] != actual[name]
                }
                errors.append(
                    f"{lock_name} is out of date "
                    f"(missing={sorted(missing)}, extra={sorted(extra)}, "
                    f"mismatched={sorted(mismatched)}); run: "
                    f"pip-compile {input_name} -o {lock_name} --strip-extras",
                )
    if errors:
        print("Lockfile consistency check failed:")
        for error in errors:
            print(f"  - {error}")
        return 1
    print("Lockfile consistency check passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
