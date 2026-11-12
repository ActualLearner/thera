"""Regression tests for the dev sidecar stand-in's repo-root resolution.

`tauri dev` does not execute the stand-in in ``src-tauri/binaries/``; tauri
copies it to ``src-tauri/target/debug/thera-backend`` and the shell spawns that
copy (ticket 20). The stand-in must therefore find the repo root by walking up
from its own directory, not by assuming a fixed depth of dirnames.
"""

from __future__ import annotations

import os
import importlib.util
import random
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MARKER = REPO_ROOT / "backend" / "scripts" / "thera_backend.py"
STANDIN = REPO_ROOT / "src-tauri" / "binaries" / "thera-backend-x86_64-unknown-linux-gnu"
TARGET_DEBUG = REPO_ROOT / "src-tauri" / "target" / "debug"
VENV_PY = REPO_ROOT / "backend" / ".venv" / "bin" / "python"

assert MARKER.exists(), f"repo root resolution broken for this test: {REPO_ROOT}"


def _print_root_env() -> dict[str, str]:
    env = dict(os.environ)
    env["THERA_BACKEND_PRINT_ROOT"] = "1"
    return env


def _copy_standin_to(destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(STANDIN, destination)
    os.chmod(destination, 0o755)
    return destination


def _run_print_root(script_copy: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(script_copy)],
        capture_output=True,
        text=True,
        timeout=60,
        env=_print_root_env(),
    )


def test_simulated_tauri_dev_copy_resolves_repo_root() -> None:
    """THE regression: the copy lives >=3 levels deep inside the repo
    (`src-tauri/target/debug/simXX/`), which broke the 3x-dirname logic."""
    sim_dir = TARGET_DEBUG / f"sim{random.randint(10**5, 10**6 - 1)}"
    sim_dir.mkdir(parents=True, exist_ok=True)
    sim_script = _copy_standin_to(sim_dir / "thera-backend")
    try:
        result = _run_print_root(sim_script)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == str(REPO_ROOT)
    finally:
        shutil.rmtree(sim_dir)


def _foreign_copy(name: str) -> Path:
    import tempfile

    foreign_dir = Path(tempfile.mkdtemp())
    return _copy_standin_to(foreign_dir / name)


def test_foreign_placement_reports_not_found() -> None:
    """A copy outside any recognizable repo reports NOT_FOUND and exits 0."""
    tmp_script = _foreign_copy("thera-backend")
    try:
        result = _run_print_root(tmp_script)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "NOT_FOUND"
    finally:
        shutil.rmtree(tmp_script.parent)


def test_real_placement_boots_real_backend_keyless(tmp_path: Path) -> None:
    """Driver-faithful spawn: the copy at its REAL `tauri dev` placement boots
    the real composition keyless (honest `DEGRADED` lines) and serves the
    sidecar protocol; never the placeholder fallback."""
    if not VENV_PY.exists():
        pytest.skip("real composition root needs backend/.venv")
    TARGET_DEBUG.mkdir(parents=True, exist_ok=True)
    copy = _copy_standin_to(TARGET_DEBUG / "thera-backend")  # git-ignored; overwrite, never delete
    with open(os.devnull, "rb") as devnull:
        env = dict(os.environ)
        for key in ("GROQ_API_KEY", "NEBIUS_API_KEY", "DEEPGRAM_API_KEY", "TYPESAFE_API_KEY"):
            env.pop(key, None)
        env["THERA_ENV_PATH"] = str(tmp_path / "missing.env")
        result = subprocess.run(
            [str(copy)],
            stdin=devnull,
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
        )
    stderr = result.stderr
    assert result.returncode == 0, result.stderr
    assert "[thera-backend] real backend up — serving sidecar protocol" in stderr
    assert "classifier: DEGRADED — no TYPESAFE_API_KEY" in stderr
    assert "placeholder" not in stderr


@pytest.mark.parametrize(
    "file_value,exported,expected",
    [
        ("key-from-dotenv", None, "key-from-dotenv"),
        ("key-from-dotenv", "exported-key", "exported-key"),
        ("${PREEXISTING_SECRET}", None, "${PREEXISTING_SECRET}"),
        (b"\xff", None, None),
    ],
)
def test_sidecar_loads_the_explicit_env_file_before_boot(
    tmp_path, monkeypatch, file_value, exported, expected
):
    spec = importlib.util.spec_from_file_location("thera_test_entry", MARKER)
    assert spec is not None and spec.loader is not None
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    env_file = tmp_path / "thera.env"
    if isinstance(file_value, bytes):
        env_file.write_bytes(file_value)
    else:
        env_file.write_text(f'GROQ_API_KEY="{file_value}"\n', encoding="utf-8")
    monkeypatch.setenv("THERA_ENV_PATH", str(env_file))
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("PREEXISTING_SECRET", "must-not-expand")
    if exported is not None:
        monkeypatch.setenv("GROQ_API_KEY", exported)
    seen: list[str | None] = []

    def record_boot(**kwargs):
        seen.append(os.environ.get("GROQ_API_KEY"))
        return SimpleNamespace(
            planner=SimpleNamespace(api_key=seen[-1]),
            warm=None, x11_pool=None,
            settings=SimpleNamespace(values=SimpleNamespace(voice_capture=False)),
            app=object(),
        )

    monkeypatch.setattr(entry, "boot", record_boot)
    monkeypatch.setattr(entry, "serve", lambda app: None)

    assert entry.main([]) == 0
    assert seen == [expected]
