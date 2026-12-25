"""Running the read-only commands the policy admits."""

import asyncio
import os
import signal
from pathlib import Path

from thera.desktop.environment import clean_environment
from thera.errors import StepFailed

TIMEOUT_S = 10.0
MAX_OUTPUT = 4000
#: Only the system's own programs, whatever the user's PATH says.
SYSTEM_PATH = "/usr/bin:/bin"


async def run_command(argv: tuple[str, ...], home: Path) -> str:
    """Run a program without a shell and return what it printed."""
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=home,
            env={**clean_environment(), "PATH": SYSTEM_PATH},
            start_new_session=True,
        )
    except OSError:
        raise StepFailed(f"{argv[0]} is not installed.") from None
    try:
        output, _ = await asyncio.wait_for(process.communicate(), TIMEOUT_S)
    except TimeoutError:
        raise StepFailed(f"{argv[0]} took longer than {TIMEOUT_S:.0f} seconds.") from None
    finally:
        if process.returncode is None:  # timed out, or the user pressed Stop
            os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
    text = output.decode(errors="replace").strip()
    if process.returncode:
        raise StepFailed(f"{argv[0]} reported a problem.", text[:300])
    return text if len(text) <= MAX_OUTPUT else f"{text[:MAX_OUTPUT]}\n…"
