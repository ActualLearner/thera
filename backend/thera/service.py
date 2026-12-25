"""The backend as the window sees it: commands go in, events come out."""

import asyncio
import logging
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import assert_never

import httpx
import msgspec

import thera
from thera import protocol as p
from thera.desktop.apps import open_with_desktop
from thera.desktop.session import DesktopSession
from thera.engine import Engine
from thera.errors import ProviderError, TheraError
from thera.history import HistoryStore
from thera.login import LoginEntry
from thera.microphone import frames, recorder
from thera.planner import Planner, PlannerSetup
from thera.providers import provider_name
from thera.settings import KeyStore, Provider, SettingsStore
from thera.speech import SpeechSetup, Transcriber
from thera.voice import Voice

log = logging.getLogger(__name__)

LINKS: dict[p.Link, str] = {
    "groq_keys": "https://console.groq.com/keys",
    "deepgram_keys": "https://console.deepgram.com/",
}
NO_RECORDER = "Thera needs parec or arecord to hear you. Install pulseaudio-utils."
NO_SPEECH_KEY = "Voice needs a Groq or Deepgram key."


class Service:
    """Wires the parts together. Must be created and used on one running event loop."""

    def __init__(
        self,
        folder: Path,
        emit: Callable[[p.Event], None],
        environment: Mapping[str, str],
        client: httpx.AsyncClient,
    ) -> None:
        self._folder = folder
        self._emit = emit
        self._settings = SettingsStore(folder / "settings.json")
        self._keys = KeyStore(folder / "keys.json", environment)
        self._login = LoginEntry(environment)
        self._desktop = DesktopSession(environment)
        self._history = HistoryStore(folder / "history.db")
        self._planner = Planner(self._planner_setup, client)
        self._transcriber = Transcriber(self._speech_setup, client)
        self._recorder = recorder(environment)
        self._engine = Engine(
            planner=self._planner, desktop=self._desktop, history=self._history, emit=self._show
        )
        self._voice = Voice(
            record=lambda: frames(self._recorder or []),
            prepare=self._transcriber.warm_up,
            transcribe=self._transcriber.transcribe,
            emit=emit,
            heard=self._engine.hear,
        )
        self._providers: dict[Provider, p.ProviderStatus] = {
            "planner": self._untested("planner"),
            "speech": self._untested("speech"),
        }
        self._models: list[str] = []
        self._tests: dict[Provider, asyncio.Task[None]] = {}
        self._query = ""

    async def handle(self, command: p.Command) -> None:
        """Carry out one command. Failures become a notice; none ends the backend."""
        try:
            await self._handle(command)
        except (TheraError, ValueError) as failure:
            self._emit(p.Notice(str(failure)))
        except Exception:
            log.exception("%s failed", type(command).__name__)
            self._emit(p.Notice("Something went wrong inside Thera. The log has the details."))

    async def close(self) -> None:
        await self._voice.close()
        for test in self._tests.values():
            test.cancel()
        await self._engine.close()
        self._history.close()
        self._desktop.close()

    async def _handle(self, command: p.Command) -> None:  # noqa: C901 - one flat case each
        match command:
            case p.Hello():
                self._emit(self._status())
                self._emit(self._engine.queue)
                self._show_history("")
                if self._engine.current is not None:
                    self._emit(self._engine.current)
            case p.Submit(goal=goal):
                self._engine.submit(goal)
            case p.Stop():
                self._voice.cancel()
                self._engine.stop()
            case p.RunNext():
                self._engine.run_next()
            case p.Answer(turn=turn, allow=allow):
                self._engine.answer(turn, allow)
            case p.Unqueue(id=identifier):
                self._engine.unqueue(identifier)
            case p.Listen():
                if reason := self._no_voice():
                    raise TheraError(reason)
                self._voice.listen()
            case p.CancelListening():
                self._voice.cancel()
            case p.ChangeSetting(name=name, value=value):
                self._change_setting(name, value)
            case p.SetKey(provider=provider, key=key):
                self._keys.set(provider, key)
                self._test(provider)
            case p.TestKey(provider=provider):
                self._test(provider)
            case p.StartOnLogin(on=on):
                try:
                    self._login.set(on)
                finally:
                    self._emit(self._status())
            case p.SearchHistory(query=query):
                self._show_history(query)
            case p.DeleteTurn(id=identifier):
                self._history.delete(identifier)
                self._show_history(self._query)
            case p.ClearHistory():
                self._history.clear()
                self._show_history("")
            case p.OpenLink(link=link):
                await open_with_desktop("xdg-open", LINKS[link], what="The link")
            case _ as unreachable:
                assert_never(unreachable)

    def _show(self, event: p.Turn | p.Queue | p.Notice) -> None:
        self._emit(event)
        if isinstance(event, p.Turn) and event.state in p.ENDED:
            self._show_history(self._query)

    # -- settings and keys ------------------------------------------------------------------

    def _change_setting(self, name: str, value: object) -> None:
        try:
            self._settings.change(name, value)
            if name == "planner_url":
                self._models = []
                self._test("planner")
        finally:
            self._emit(self._status())  # also puts a refused value back in the window

    def _test(self, provider: Provider) -> None:
        """Try a key in the background and report on it."""
        if running := self._tests.pop(provider, None):
            running.cancel()
        self._providers[provider] = self._untested(provider)
        needs_key = provider == "speech" or self._planner_name() == "Groq"
        if self._providers[provider].source != "none" or not needs_key:
            self._report(provider, "testing")
            self._tests[provider] = asyncio.create_task(self._run_test(provider))
        self._emit(self._status())

    async def _run_test(self, provider: Provider) -> None:
        try:
            if provider == "planner":
                self._models = await self._planner.models()
            else:
                await self._transcriber.test_deepgram()
            self._report(provider, "working")
        except ProviderError as problem:
            self._report(provider, "failing", str(problem))
        self._emit(self._status())

    def _report(self, provider: Provider, state: p.KeyState, detail: str = "") -> None:
        self._providers[provider] = msgspec.structs.replace(
            self._providers[provider], state=state, detail=detail
        )

    def _untested(self, provider: Provider) -> p.ProviderStatus:
        key = self._keys.get(provider)
        hint = key[-4:] if len(key) > 12 else ""
        return p.ProviderStatus(self._keys.source(provider), hint, "untested")

    def _planner_name(self) -> str:
        return provider_name(self._settings.current.planner_url)

    def _planner_setup(self) -> PlannerSetup:
        settings, key = self._settings.current, self._keys.get("planner")
        if self._keys.source("planner") == "environment" and self._planner_name() != "Groq":
            key = ""  # GROQ_API_KEY is for Groq; no other server gets to see it
        return PlannerSetup(
            settings.planner_url, settings.planner_model, key, settings.share_titles
        )

    def _speech_setup(self) -> SpeechSetup:
        settings, planner = self._settings.current, self._planner_setup()
        return SpeechSetup(
            deepgram_key=self._keys.get("speech"),
            deepgram_model=settings.deepgram_model,
            planner_url=planner.url,
            planner_key=planner.key,
            whisper_model=settings.whisper_model,
        )

    def _no_voice(self) -> str:
        if self._recorder is None:
            return NO_RECORDER
        return "" if self._transcriber.is_ready else NO_SPEECH_KEY

    def _status(self) -> p.Status:
        return p.Status(
            settings=self._settings.current,
            providers=self._providers,
            models=self._models,
            starts_on_login=self._login.is_on,
            no_control=self._desktop.no_control,
            no_voice=self._no_voice(),
            folder=str(self._folder),
            version=thera.__version__,
        )

    def _show_history(self, query: str) -> None:
        self._query = query
        self._emit(p.History(query, self._history.search(query), self._history.total()))
