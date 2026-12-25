"""One spoken sentence at a time: listen, transcribe, hand over the text."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine

from thera.errors import TheraError
from thera.microphone import record_sentence
from thera.protocol import Microphone

log = logging.getLogger(__name__)


class Voice:
    def __init__(
        self,
        *,
        record: Callable[[], AsyncIterator[bytes]],
        #: Runs while the user speaks, for whatever makes `transcribe` quicker.
        prepare: Callable[[], Coroutine[None, None, None]],
        transcribe: Callable[[bytes], Awaitable[str]],
        emit: Callable[[Microphone], None],
        #: Gets the text and the moment the speaker stopped (time.monotonic).
        heard: Callable[[str, float], None],
    ) -> None:
        self._record = record
        self._prepare = prepare
        self._transcribe = transcribe
        self._emit = emit
        self._heard = heard
        self._task: asyncio.Task[None] | None = None
        self._finish = asyncio.Event()

    @property
    def is_listening(self) -> bool:
        return self._task is not None and not self._task.done()

    def listen(self) -> None:
        """Start listening. While listening already, take what was said so far."""
        if self.is_listening:
            self._finish.set()
            return
        self._finish = asyncio.Event()
        self._task = asyncio.create_task(self._listen())

    def cancel(self) -> None:
        """Close the microphone and forget what was said."""
        if self._task is not None:
            self._task.cancel()

    async def close(self) -> None:
        """Close the microphone for good."""
        self.cancel()
        if self._task is not None:
            await self._task

    async def _listen(self) -> None:
        problem = ""
        preparing = asyncio.create_task(self._prepare())
        try:
            self._emit(Microphone("listening"))
            source = self._record()
            try:
                sound = await record_sentence(
                    source,
                    finish=self._finish,
                    on_level=lambda level: self._emit(Microphone("listening", level)),
                )
                stopped = time.monotonic()
            finally:
                await source.aclose()  # type: ignore[attr-defined] # an async generator
            self._emit(Microphone("transcribing"))
            text = await self._transcribe(sound)
            if text:
                self._heard(text, stopped)
            else:
                problem = "Thera could not make out any words."
        except TheraError as failure:
            problem = str(failure)
        except asyncio.CancelledError:
            pass  # the user changed their mind
        except Exception:
            log.exception("listening failed")
            problem = "Something went wrong while listening. The log has the details."
        finally:
            preparing.cancel()
            self._emit(Microphone("off", problem=problem))
