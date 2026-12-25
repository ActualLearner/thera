"""Runs the backend: commands from stdin, events to stdout, until the window closes stdin."""

import asyncio
import logging
import logging.handlers
import os
import signal
import sys
from pathlib import Path

import httpx
import msgspec

import thera
from thera.protocol import Command, Event
from thera.service import Service
from thera.settings import thera_home

log = logging.getLogger("thera")

_MAX_LINE = 1_000_000


def start_log(folder: Path) -> None:
    """Log to a small file. It gets what failed, never goals, window titles or keys."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    handler = logging.handlers.RotatingFileHandler(
        folder / "log.txt", maxBytes=500_000, backupCount=1, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs every address


async def serve(folder: Path) -> None:
    loop, done = asyncio.get_running_loop(), asyncio.Event()
    for ending in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(ending, done.set)
    encoder = msgspec.json.Encoder()

    def emit(event: Event) -> None:
        try:
            sys.stdout.buffer.write(encoder.encode(event) + b"\n")
            sys.stdout.buffer.flush()
        except BrokenPipeError:
            done.set()  # the window is gone

    reader = asyncio.StreamReader(limit=_MAX_LINE)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    # Connections outlast a spoken sentence, so that goals in a row need no new handshakes.
    limits = httpx.Limits(keepalive_expiry=60)
    async with httpx.AsyncClient(follow_redirects=False, limits=limits) as client:
        service = Service(folder, emit, os.environ, client)
        commands = asyncio.create_task(_read_commands(reader, service))
        commands.add_done_callback(lambda _: done.set())
        await done.wait()
        commands.cancel()
        await service.close()


async def _read_commands(reader: asyncio.StreamReader, service: Service) -> None:
    decoder = msgspec.json.Decoder(Command)
    while line := await reader.readline():
        try:
            command = decoder.decode(line)
        except msgspec.DecodeError as problem:
            log.error("ignored a command: %s", problem)
            continue
        await service.handle(command)


def main() -> None:
    folder = thera_home()
    start_log(folder)
    log.info("Thera %s started", thera.__version__)
    try:
        asyncio.run(serve(folder))
    except Exception:
        log.exception("the backend stopped")
        raise
    log.info("Thera stopped")


if __name__ == "__main__":
    main()
