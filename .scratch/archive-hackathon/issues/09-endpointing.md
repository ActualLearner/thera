# 09: Endpointing — VAD floor + semantic classifier accelerator

**Status:** implemented, hermetic — real audio hardware not exercised; VAD verified against injected chunk feeds; real speech endpoints pending a desktop session
**Blocked by:** 01, 03

**What to build:**

- [x] Local VAD (~400ms silence) — the hard endpoint that always fires
- [x] Hosted classifier on partial transcripts (~40ms/chunk) — fires sooner (~350ms) when the thought is complete; suppresses mid-thought firing

Replaces push-to-talk release as the trigger. Decision recorded in `.scratch/thera/open-questions.md` (2026-10-14); classifier-only was rejected.

## Delivered

- `backend/thera/audio/endpointing.py` — the settled policy, split so ownership is explicit:
  - **`SilenceVad` is the hard authority.** It accumulates verified silence from injected `SpeechChunk` frames and reports `floor_reached`. The controller checks the floor **first** and fires `VAD_FLOOR` without consulting the classifier. `DEFAULT_VAD_FLOOR_S = 0.400` is a documented design target (not a measured latency).
  - **`EndpointingController` is the timing policy.** `observe_partial(text)` is the only classifier call site (ticket-03 `is_complete`, one call per partial, empty partials skipped). Positive evidence can accelerate only when the VAD has already accumulated `DEFAULT_ACCELERATOR_SILENCE_S = 0.350` of silence; the endpoint then fires with `EndpointReason.CLASSIFIER`. `False`, a degraded/dead client, or a non-bool answer never accelerates, never gates, and never suppresses the floor. Classifier evidence alone is inert: decisions are only emitted on audio-chunk boundaries after VAD silence.
  - Speech frames reset silence **and clear stale classifier evidence**, so a finished sentence cannot accelerate the next one.
  - Unclear VAD frames (`speech=None`), corrupt durations, and frames that are not `SpeechChunk`s at all (`None`, `"x"`, `{"speech": False}`, `42`, …) are no evidence: they neither add silence nor reset it, and they can never raise out of `run()` or the pipeline. Nothing is fabricated.
  - `run(source)` consumes an injected chunk feed until an endpoint; source exhaustion fires `SOURCE_ENDED`, a source exception fires `SOURCE_FAILED`. Every way the stream can stop produces a hard endpoint instead of a hang.
  - Constructor misuse (bad floor/accelerator ordering, non-callable clock, classifier without `is_complete`) is the only fail-loud path (`ValueError`). Data/degradation paths never raise.
- `backend/thera/execution/pipeline.py` — endpointing is the default trigger path via `handle_audio_source(source)`: the controller decides when the turn ends, then the unchanged STT → Tier-1 plan → execute slice runs on the captured audio and `PipelineResult.endpoint` carries the decision. `handle_utterance(audio)` is untouched as the manual / push-to-talk-release fallback (no backend PTT code existed to remove; settings still expose `hold-to-talk`). A failed source fires the endpoint but is **not** sent to STT/planning — acting on a truncated utterance is worse than stopping (HUD `stopped`).
- `backend/tests/test_endpointing.py` — 48 hermetic tests: floor timing/configurability, speech reset, unclear/corrupt/misshapen-frame no-evidence semantics, injected-clock chunk gaps, accelerator early fire, not-complete suppression, dead/degraded classifier fallback, classifier-only-is-inert, stale-evidence clearing, terminal/reset behaviour, source end/failure, constructor misuse, and pipeline trigger integration (`test_pipeline.py` untouched).

## Honest caveats / pending a desktop session

- **Decision-based VAD, not audio analysis.** Chunks carry a speech/silence/unclear flag from a capture front-end; the silence/floor/accelerator policy is real and tested, but no PCM frame, microphone, webrtcvad, or silero model is exercised here. A real energy/WebRTC/silero adapter is the one missing piece at the capture boundary.
- **No measured latencies.** ~400ms floor, ~350ms accelerator, and ~40ms/classifier call are design targets from the settled decision. Nothing here measured the hosted classifier; ticket 03's probe + a real `TYPESAFE_API_KEY` still gate any latency claim.
- **The current Parakeet seam is non-streaming**, so `handle_audio_source` exercises the VAD floor end to end; the classifier accelerator is wired and tested at the `EndpointingController.observe_partial` seam and will activate when streaming STT feeds partials.
- **The classifier contract conflates "not complete" with "degraded"** (`is_complete` returns `False` for both, per ticket 03). Behaviour is identical by design (no acceleration, defer to the floor); `EndpointDecision.classifier_evidence` documents `False` as "no positive evidence", not a claim of completeness.
- **Garbage-only streams cannot reach the VAD floor without fabricating silence.** A finite stream consisting solely of unrecognized frames ends as `SOURCE_ENDED` (still a hard endpoint, never `SOURCE_FAILED`, never a raise); garbage interleaved with real silence reaches `VAD_FLOOR`. This is the honest consequence of "unclear data is no evidence".
- **`observe_partial` is synchronous** and may take as long as the client's 2s hard cap. It is deliberately *not* on the audio-chunk path, so it cannot delay the VAD floor; feed it from the STT consumer.
- No `src-tauri/` or `src/hud/` changes; no frozen-contract changes. Real microphone capture and the HUD listening indicator remain desktop-session work.

Review follow-ups folded: misshapen frames (including non-`SpeechChunk` objects) are no-evidence at both the VAD and controller layers, with mid-stream, source-level, and pipeline-level regression tests; the source-failure test now pins the structural claim that the failure path never consults the classifier (`classifier.calls == []`).

Suite: backend **484 → 532 green**; `node --test` **29 unchanged**; `backend/thera/contracts.py` untouched.
