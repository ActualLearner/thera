# 03: Hosted classifier client (interrupt labels + endpoint completeness)

**Status:** implemented, hermetic — real-key verification pending (no TYPESAFE_API_KEY on this machine; p50/p99 unverified)
**Blocked by:** 00

**What to build:**

- [x] Pick hosted vendor: <100ms, ~free tier, no training; serves BOTH `abort/steer/enqueue/ignore` labelling and the boolean "is this partial thought complete?" — **Jev (TypeSafe), `jev-latest`** (ADR-0007 candidate; survey in `docs/research/intent-classifier-options.md`)
- [x] `ClassifierClient` implementation behind the frozen contract; one client reused by endpointing (09) and barge-in (10)

## Done

- Survey + ADR-0007 candidate recorded (`docs/research/intent-classifier-options.md`, `docs/adr/0007-classifier-provider.md`).
- `backend/thera/classifier/jev_client.py`: `JevClassifierClient` speaking plain HTTPS to `POST https://api.typesafe.ai/v1/systemone` (official API reference fetched and followed: request `{state, model, questions}`, response `answers` map — the `noul` answer carries only `{type, noul}`, no confidence field).
  - Contract methods degrade, never raise: corrupt/missing data, unknown label, HTTP 401/429/529, timeout, network error, missing key → `InterruptLabel.IGNORE` / `is_complete=False` with a logged reason. Constructor misuse (bad timeout / bad threshold / non-string key / unknown question key) → fail-loud `ValueError`.
  - `is_complete` thresholds the raw `noul` probability at `DEFAULT_COMPLETENESS_THRESHOLD = 0.8` (conservative: a premature "complete" cuts the user off mid-thought; the VAD floor is the hard endpoint either way — threshold tuning gated on measured p50/p99 per ADR-0007).
  - Rich seams for tickets 09/10 and the probe: `classify_interrupt_detailed` / `completeness_detailed` expose raw choice/probabilities/confidence and probability; `evaluate()` packs BOTH questions into one POST over the same state (ADR-0007 parallel evaluation).
  - Injectable transport (httpx-shaped `post`) + injectable clock; key from `TYPESAFE_API_KEY` (explicitly *no* `NEBIUS_API_KEY` fallback — Jev is not Nebius, per the ADR), model `jev-latest` via `TYPESAFE_MODEL`, URL via `TYPESAFE_URL`; timeout 2.0s hard cap.
- `backend/scripts/classifier_probe.py`: per-call p50/p99/min/max wall time + answers/confidences; prints honest setup instructions and exits 2 when the key is absent. Nothing faked.
- Tests: `backend/tests/test_jev_classifier.py` — 39 tests (happy parse, all four labels, unknown label, timeout, HTTP 401/429/529, corrupt/empty bodies, missing key, env overrides, request wire shape, packed one-POST evaluate, threshold semantics, constructor-misuse ValueError, injected-clock latency math, transport seam network-free).
- Suite: 189 → **228 green**. `backend/thera/contracts.py` untouched (frozen).

## Honest caveats — unverified without a real key

- **p50/p99 unverified until a real key is used.** Vendor claims 70–500ms typical; third party saw ~150ms; nothing measured from this client. Run `scripts/classifier_probe.py` before trusting the <100ms target (noted in client docstring too).
- Key absent on this machine: early-access waitlist (ADR-0007 action item — request now, early).
- 429/529 backoff-retry shim not built (SDK default policy does it; our client degrades single-shot per the "never gates" rule).
- Threshold 0.8 + criteria rubric wording are provisional until real-key measurements.
- Real-key smoke of the probe + registration in `docs/adr/0007` status flip (Proposed → Accepted) remain open.
