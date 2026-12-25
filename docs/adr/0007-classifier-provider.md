# ADR-0007: Hosted Classifier Provider (Jev via TypeSafe for Interrupt Labels + Endpoint Completeness)

**Status:** Superseded by [ADR-0011](0011-spoken-phrases.md)
**Date:** 2026-10-17

## Context

Two consumers need the same hosted classifier (ticket 03, one `ClassifierClient`, frozen contract in `backend/thera/contracts.py`):

- **Barge-in interrupts (ticket 10, ADR-0003):** map a user utterance heard *while the Executor or Tier 2 is running* to `abort / steer / enqueue / ignore`.
- **Endpointing accelerator (ticket 09, settled design):** a boolean "is this partial spoken thought complete?" that fires *before* the local VAD floor (~400ms silence) when the thought is obviously complete, and suppresses firing mid-thought. VAD remains the hard endpoint that always fires.

Settled criteria (`.scratch/thera/open-questions.md`, 2026-10-14): the classifier is a **hosted** service, **no local training**, service latency target **<100ms** (typical-case; VAD floor tolerates tails), cost **~0**. Survey in `docs/research/intent-classifier-options.md`.

ADR-0003 described a "Jev-style discrete, non-autoregressive classifier (~30ms forward pass, local-first)". The survey verified that a hosted product with exactly this shape now exists: **Jev, TypeSafe's System-One decision model** (`POST https://api.typesafe.ai/v1/systemone`, model `jev-latest`) — a non-generating decision model whose question primitives are `choice` (fixed option set + calibrated distribution + confidence), `noul` (boolean probability), and `score`, all evaluated **in parallel on one state in one call**.

## Decision

- Adopt **Jev (TypeSafe), pinned to `jev-1.13.0`** (via `jev-latest` until thresholds are tuned) as the hosted `ClassifierClient` backend, behind the frozen contract. Requests are plain text (STT transcripts), so no contract change is needed: `classify_interrupt(transcript)` still takes a transcript.
- **One call, both jobs, via native primitives:** the interrupt path sends a `choice` question with criteria = `abort / steer / enqueue / ignore`; the endpointing path sends a `noul` question ("is this partial spoken thought complete?"). Each path uses one HTTPS POST returning its answer with **calibrated confidence**, consumed the same way the Pipeline's `min_confidence` dispatch threshold consumes confidence. Where both questions are wanted over the same state, they are packed into one request (parallel evaluation adds almost no latency).
- **Latency is styled as accelerator, never gate:** target <100ms typical-case. Vendor reference is 70–500ms; an independent voice-agent benchmark measured ~150ms per call. The VAD floor stays the hard endpoint (fires regardless), so a slow `ignore` or slow completeness call degrades to "no-op" — it never stalls the interaction. Measured p50/p99 from the real client gates the migration from provisional thresholds.
- **Cost:** $0.042 per million input tokens, output tokens free (official model page). A demo-scale session is effectively free; no free-tier negotiation required operationally.
- **Action on access risk:** the API is in early access (waitlist) — request a key *now*, early in ticket 03, not at demo time.

## Consequences

- The classifier provider is **not** sponsor infrastructure (Jev is neither Nebius nor NVIDIA). This is a deliberate criteria-over-sentiment call; the demo stack still runs Tier 1/2 Nemotron + Parakeet on Nebius Token Factory and (optionally) Nemotron-3.5-Lightning via NIM, so sponsor infra remains load-bearing elsewhere. If a driver reverses this, the documented fallback chain is: Groq free tier `openai/gpt-oss-20b` with `strict: true` JSON schema (free, kept warm) → Nebius Token Factory `meta-llama/Meta-Llama-3.1-8B-Instruct-fast` with `response_format: json_schema` (sponsor-aligned; requires a bank-card account).
- Two call-site behaviors must be pinned against measurement, not against this ADR: (1) per-answer confidence feeding `min_confidence` dispatch; (2) p50/p99 per request from the client. Contract tests keep both behind `ClassifierClient`, so vendor swap is a config change.
- `amend` stays absent from the criteria set (ADR-0003): any mid-flight redirect is `steer`; patch-vs-replace is decided later by Tier 1/2, not by the classifier.
- The ~30ms "single forward pass" wording in ADR-0003 read as *audio-time* is superseded by this ADR: the classifier consumes **transcripts**, and its single-pass attribute lives in the model itself, reached over the network at the latencies above.
- Exact Jev free-credit amount at sign-up is unpublished; at $0.042/MTok the total cost of a hackathon demo is negligible either way. Rate limits are per-organization (console-gated exact numbers) — plenty for a single-user, single-threaded Executor demo.

## Out of Scope

- Local GLiNER/NeMo/SetFit heads (explicitly rejected by the settled decision — does not re-open ticket 02 objections; PRD classifier source remains hosted only).
- Fine-tuning or per-account adaptation of Jev (the product doesn't offer it; domain tuning happens in question `criteria`/`instructions` and in prompt context, which mirrors ADR-0003's consolidation of `amend` into `steer`).
- Serving both jobs from different vendors (rejected: duplicates the waitlist/latency measurement burden and breaks the "one client" property the two tickets rely on).

## Alternatives Considered

- **Groq free tier, `openai/gpt-oss-20b` strict JSON schema — runner-up, kept warm.** Free plan verifiably includes it (30 RPM / 1K RPD / 8K TPM) with constrained-decoding schema guarantees. Rejected as primary: it is a 20B generator doing classification-as-generation (more moving parts, no calibrated per-question boolean), and free-tier RPM/RPD ceilings are tight for per-chunk endpointing polling. Becomes primary if Jev access or its measured latency fails.
- **Nebius Token Factory `meta-llama/Meta-Llama-3.1-8B-Instruct-fast` (`json_schema`, $0.03/M in / $0.09/M out).** Sponsor-aligned and cheap, but public serverless endpoints carry an explicit no-region/no-guarantee notice, latency is unverified, onboarding requires a bank card, and small-model serverless availability is volatile (Aug 2026 deprecations already pruned Qwen3-32B and Llama-3.3-70B).
- **NVIDIA NIM hosted trial (e.g. `nemotron-3.5-lightning-30b-a3b`).** Strong sponsor fit and structured-output-trained mid-2026 Nemotron models, but hosted-endpoint latency and guided-JSON support on the cloud endpoints are unverified; trial limits are secondary-sourced only. Deferred to a demo-day diversity option.
- **HF Inference Providers / `hf-inference` CPU classifiers and zero-shot NLI.** Verified: no monthly credits for free users ($2/mo on PRO only), hf-inference focuses on CPU text-classification. Two-call problem (one pipeline call per question) plus unverified latency: fails both criteria.
- **Fireworks AI / Together AI.** Fireworks has no permanent free tier (a $1 trial credit only). Together has structured outputs and cheap per-token pricing but no published free tier and unverified latency; nothing beats Groq's verifiably-free path.
- **Training anything locally (SetFit, NeMo head, GLiNER).** Rejected again by the settled 2026-10-14 decision; not revisited.

## Addendum (2026-10-26): the Groq fallback becomes primary-when-no-Jev — and one POST covers both jobs

Evidence base: `docs/research/free-provider-options-2026-10-26.md` (Q1),
fetched and primary-source-verified on 2026-10-26; produced alongside
ticket 23.

**Decision (fallback → primary-when-no-Jev):** while the Jev (TypeSafe)
waitlist stays closed, the classifier leg is served by **Groq free tier,
model `openai/gpt-oss-20b`, strict structured outputs**, against the
OpenAI-compatible base `https://api.groq.com/openai/v1` (completions at
`/chat/completions`). Env: `GROQ_API_KEY`, model override
`GROQ_CLASSIFIER_MODEL` (default the pinned model above), URL override
`GROQ_CLASSIFIER_URL` — provider-namespaced like the existing
`TYPESAFE_*`/`NEBIUS_*` families (the research doc's generic
`CLASSIFIER_MODEL`/`CLASSIFIER_BASE_URL` names are superseded by these).
Selection order in `composition.boot` (keyless-first honesty preserved):
a resolved TypeSafe key keeps Jev primary (the calibration win); a
`GROQ_API_KEY` otherwise promotes the Groq fallback with an open boot note
(`classifier: Groq fallback — no TYPESAFE_API_KEY; …`); no key anywhere
keeps the existing floor-agreeing degraded behavior and its byte-identical
`classifier: DEGRADED — no TYPESAFE_API_KEY; …` line — the no-key demo
safety net never regresses. An explicitly empty `TYPESAFE_API_KEY`-slot
value (boot param `classifier_api_key=""`) pins the floor and skips the
fallback leg deliberately.

**Correction of the stale "two prompts needed in practice" claim:** the
original Decision's packed one-call wording assumed per-question prompts
would be needed in practice. That stale note does not appear in this ADR's
body — it lives in the 10-17 survey's verifier table,
`docs/research/intent-classifier-options.md` (Q1 row 2, "two prompts needed
in practice"). It is stale: with the single multi-purpose strict schema
`thera_verdict` — `{action: enum[abort|steer|enqueue|ignore], complete:
bool}`, all fields `required`, `additionalProperties: false` (`strict:
true`) — **one POST returns both frozen-contract verdicts**, pinned
hermetically by a fake-call-count test. Groq's constrained-decoding
guarantee makes the reply always-parseable, so no best-effort retry path is
needed. This is the one improvement over the survey's runner-up shape; the
strict guarantee is a vendor claim verified from
console.groq.com/docs/structured-outputs on 2026-10-26, not yet by our own
live call.

**Confidence calibration caveat (read before trusting any Groq "confidence"):**
Groq's gpt-oss verdict carries **no calibrated confidence** — Jev's
calibrated `choice`/`probabilities`/`confidence` have no strict-JSON
equivalent, and any self-declared confidence a generator emits inside its
own answer is *self-reported, not calibrated*. The shipped client therefore
omits a confidence field from the schema entirely and leaves
`InterruptVerdict.confidence`/`probabilities` as `None`; consumers that
threshold on `min_confidence` must treat those as absent (advisory), and
the Groq leg is capped at the same accelerator-only role the contract
already guarantees (labels degrade to `ignore`, completeness defers to the
VAD floor).

**Latency stays Open-until-probed:** nothing in this amendment changes the
"measured p50/p99 gate threshold tuning" rule. Groq publishes no
TTFT/E2E figure for `openai/gpt-oss-20b` — the leg's real p50/p99 remain
unverified until a real `GROQ_API_KEY` runs
`backend/scripts/classifier_probe.py --provider groq` (which now accepts
the leg explicitly, defaulting to auto-by-env). If the measured p99 misses
the ~400ms VAD-floor band, `reasoning_effort` is the first knob, and
`qwen/qwen3.8-27b` (same free plan, strict mode) is the same-client swap.

Shipped with ticket 23: `thera.classifier.groq_client.GroqClassifierClient`
(implementing the frozen seam with the same degradation contract and the
same typed verdicts as the Jev client — extracted verbatim to
`thera.classifier.verdicts`), the boot selection above, and the probe's
`--provider {typesafe,groq}` auto-by-env mode. Out of scope, unchanged:
Gemini free-tier runner-up (kept warm), the Nebius fallback, and Jev's
waitlist race.
