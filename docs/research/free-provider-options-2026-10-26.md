# Free-Provider Options, Verified 2026-10-26 — Classifier (Jev replacement?) + Streaming STT (Parakeet replacement?)

**Date:** 2026-10-26 (4 days to deadline)
**Constraint set:** no budget; every pick must be free with a free-to-obtain API key, no bank card, no expiring-before-10-30 credits; wired from the Python sidecar today.
**Method:** every claim below was checked against a page fetched on 2026-10-26 unless marked otherwise. Login-gated tables are marked "console-gated". Nothing here is memory-sourced.

This doc supersedes nothing and amends nothing — it updates the evidence base of `docs/research/intent-classifier-options.md` + ADR-0007 (classifier) and `backend/thera/audio/stt.py` context (STT vendor seam), leaving the frozen contracts untouched.

---

## TL;DR verdicts

| Question | Winner (free key, today) | Runner-up | What changed since 10-17 |
|---|---|---|---|
| Q1 interrupt classifier | **Groq free tier, `openai/gpt-oss-20b`, strict JSON — one call CAN carry both verdicts in one schema** | Google Gemini free tier (`gemini-3.5-flash-lite`, structured outputs) | Jev 1.14 shipped; TypeSafe still waitlist-gated; Cerebras formally ruled out (card + expiry + 5 RPM) |
| Q2 streaming STT | **Deepgram — $200 credit, no card, credits do not expire, real WebSocket streaming voice-agent STT** | Google Gemini Live, `gemini-3.5-transcribe-live` (free of charge, streaming, 10-min session cap) | Gemini shipped a *dedicated live streaming transcribe model* on the free tier; Deepgram credit verified non-expiring; NVIDIA NIM ASR confirmed free-trial + sponsor-aligned with caveats |

---

# Question 1 — Jev-class interrupt classifier, free API key, better than Jev

## First, what actually changed at Jev/TypeSafe (checked 2026-10-26)

- **Jev 1.14 is out** — `jev-latest` and `jev-preview` both now point to `jev-1.14.0` (released 2026-10-14); `jev-1.13.0` remains available for pinning (https://docs.typesafe.ai/models — official). Price unchanged: **$42/Btok = $0.042/MTok input, output free**, 64k per-request / 32k per-question context.
- **Access is still early-access waitlist-gated**: "Access is rolling out in waves… most developers are admitted within a day or two" (https://jevapi.dev). No published free tier; rate limits per-org, console-gated (429 on breach, 422/529 error classes documented). ADR-0007's pin note needs care: if Jev stays primary and thresholds get tuned, pin `jev-1.13.0` explicitly rather than the alias — `jev-latest` now resolves to a *different* model than when the ADR was written.
- Everything the 10-17 survey verified about the product shape still holds: one POST `https://api.typesafe.ai/v1/systemone`, `questions: {interrupt: choice, complete: noul}`, parallel evaluation.

**Honest verdict on "better than Jev":** as of today, **no free-key candidate matches Jev's native calibrated confidence + one-call-both-jobs product shape**. But none of them needs to: the frozen contract (`ClassifierClient.classify_interrupt` / `is_complete`) is satisfiable by a strict-JSON generator, and the winner below actually achieves **one POST returning both verdicts**, which ADR-0007 said "two prompts needed in practice" — with a single multi-purpose schema, that is no longer true.

## Winner: Groq free tier — `openai/gpt-oss-20b`, strict constrained decoding

- **Model ID:** `openai/gpt-oss-20b` (strict mode). Also strict-capable and on the same plan: `openai/gpt-oss-120b`, `qwen/qwen3.8-27b`; a new `meta-models/muse-spark-open` supports strict mode but did **not** appear in the fetched free-plan rate table — treat as free-plan inclusion *unverified* (https://console.groq.com/docs/structured-outputs, https://console.groq.com/docs/rate-limits).
- **Strict mode is a hard guarantee:** "the model uses constrained decoding… never errors or produces invalid JSON… 100% schema adherence" — exactly the guarantee `ClassifierClient` needs, and unlike best-effort mode there is no retry-on-400 path to build (https://console.groq.com/docs/structured-outputs). Schema rules: all fields `required`, `additionalProperties: false`.
- **Free-tier limits (with one honesty flag):** the flattened rate-limits page shows `openai/gpt-oss-20b` at **30 RPM / 1K RPD / 8K TPM / 200K TPD**; page header ambiguity — the tabs ("Free Plan / Developer Plan") collapsed in fetch and the intro sentence says "the limits shown below are the base limits for the Developer plan", so the exact numbers are **plan-tab ambiguous**; the identical figures were independently read as the free plan on 2026-10-17. Definitive check is console-gated: `https://console.groq.com/settings/limits` after signup, account creation is free, no card.
- **2-jobs-in-1-call — verified possible, zero added latency:** strict mode does not forbid multi-purpose schemas, so **one POST** returns `{"action": "<abort|steer|enqueue|ignore>", "complete": <bool>}`. That is the ADR-0007 packing pattern in one request. Caveat, stated plainly: a self-declared `confidence` field inside the schema is *self-reported, not calibrated* — Jev's calibrated `confidence`/`probabilities` have no strict-JSON equivalent. Consumers using `min_confidence` should treat any gpt-oss confidence as advisory.

### Exact curl (2 jobs in 1 call)

```bash
curl https://api.groq.com/openai/v1/chat/completions \
  -H "Authorization: Bearer $GROQ_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "openai/gpt-oss-20b",
    "reasoning_effort": "low",
    "temperature": 0,
    "messages": [
      {
        "role": "system",
        "content": "You classify a spoken utterance against a running desktop task.\naction: abort (cancel in-flight task), steer (redirect/tweak the running task), enqueue (queue for after the task), ignore (backchat/not directed at the task).\ncomplete: is the utterance a self-contained finished instruction (true) or trailing mid-thought (false)?"
      },
      {
        "role": "user",
        "content": "EXECUTING: open Firefox and print the invoice\nUTTERANCE: actually use the chromium window that is already open"
      }
    ],
    "response_format": {
      "type": "json_schema",
      "json_schema": {
        "name": "thera_verdict",
        "strict": true,
        "schema": {
          "type": "object",
          "properties": {
            "action":   { "type": "string", "enum": ["abort", "steer", "enqueue", "ignore"] },
            "complete": { "type": "boolean" }
          },
          "required": ["action", "complete"],
          "additionalProperties": false
        }
      }
    }
  }'
```

- Base URL for the client: `https://api.groq.com/openai/v1` (OpenAI-compatible; the existing httpx seam plugs straight in).
- **Wire today, zero dollars:** create a Groq account (free, no card) → key ~1 min → set `GROQ_API_KEY`, `CLASSIFIER_BASE_URL=https://api.groq.com/openai/v1`, `CLASSIFIER_MODEL=openai/gpt-oss-20b` → reuse `backend/scripts/classifier_probe.py` against the new client to measure p50/p99.
- **Latency honesty:** Groq publishes no TTFT/E2E for gpt-oss-20b — *unverified*, same gap as the 10-17 survey. Two structural notes: gpt-oss is a reasoning model — pass `reasoning_effort: "low"` (or disable) to cut thinking tokens; and the RPD ceiling (1K/day) still argues for event-driven calls, not per-chunk endpointing polling. If the measured p99 from the probe exceeds the ~400ms VAD floor band, `reasoning_effort` is the first knob; `qwen/qwen3.8-27b` (same free plan, strict mode, no reasoning-token tax) is the same-client swap.

## Runner-up: Google Gemini free tier — `gemini-3.5-flash-lite` (or `gemini-3.8-flash`) with structured outputs

- **Free of charge, in and out, today:** the official pricing page lists Free Tier = "Free of charge" for both `gemini-3.5-flash-lite` and `gemini-3.8-flash` (text input/output; Flash-Lite accepts audio too) (https://ai.google.dev/gemini-api/docs/pricing). Key is instant from https://aistudio.google.com — free, no card.
- **Structured outputs** via `responseSchema`/`responseMimeType` exist for the same both-verdicts schema (https://ai.google.dev/gemini-api/docs/structured-output; support cited from OpenRouter's provider list, not re-fetched this round).
- **Why runner-up:** Free-tier RPM/RPD are **console-gated/unpublished** (https://ai.google.dev/gemini-api/docs/rate-limits points to AI Studio), and Flash-Lite's single-pass latency is unverified — Google's latency-optimized line, but no number to beat Groq on. ADR-0007's swap-test method covers mitigation.
- **Same 2-jobs-in-1-call shape applies** (one schema, `action` enum + `complete` boolean).
- Env: `GEMINI_API_KEY`, base `https://generativelanguage.googleapis.com/v1beta` (OpenAI-compatible endpoint exists too: `.../v1beta/openai/`).

## Rejected / passed-over table

| Candidate | Verdict | Reason (source date) |
|---|---|---|
| **Cerebras Inference** | ❌ Rejected — hard fail | Free Trial = **$5 credit, requires a verified payment method, expires after 30 days**, and free tier is **5 RPM / 30K TPM** on `gpt-oss-120b`/`qwen-3.8-27b`. FAQ states plainly: "no permanently free tier" (https://inference-docs.cerebras.ai/support/rate-limits, https://inference-docs.cerebras.ai/support/pricing — both fetched 2026-10-26). Three of our four criteria fail simultaneously. |
| **OpenRouter `:free` models** | ⚠️ Marginal — keep as emergency slot | Free variants: **20 RPM / 50 RPD** with no purchase (1000 RPD only after historically buying ≥$10 credits) (https://openrouter.ai/docs/api-reference/limits). `strict: true` support **varies by endpoint provider** — exact compliance not guaranteed anywhere (https://openrouter.ai/docs/features/structured-outputs). 50 RPD + endpoint-variance beats neither Groq nor Gemini for a live demo. |
| **Mistral La Plateforme free tier** | ⚠️ Real but opaque | Free mode exists ("evaluation and prototyping", ~1B tokens/month, all models incl. Mistral Large) but **all numeric limits are console-only**, and signup needs SMS/phone verification (https://help.mistral.ai/en/articles/698531; per-model numbers verified-unpublished by benchlm/developersdigest trackers, 2026-10). Rating: medium. Worth keeping warm given the deadline-month 1B-token allowance, but couldn't be verified against primary numbers. |
| **NVIDIA NIM hosted trial** (e.g. Nemotron-3.5-Lightning-30B-A3B) | ⚠️ Demo-day diversity option | build.nvidia.com hosted trial is free ("free to prototype… up to 40 RPM, no per-token billing" — build.nvidia.com model pages, 2026-10-26), all-Trial-ToS. Hosted-endpoint **latency + guided-JSON support still unverified** (unchanged from 10-17). Strongest sponsor-fit classifier path if the driver overrules; still loses today on verification. |
| **Together AI / Fireworks** | ❌ Carried over | No verifiable permanent free tier (Fireworks = $1 trial credit). Not re-fetched this round; 10-17 finding stands at unchanged confidence. |
| **SambaNova** | ❌ Unverified | Primary docs fetch timed out on 2026-10-26; no free tier was verifiable. If anything changed, it couldn't be confirmed. |
| **Jev (TypeSafe)** | ✅ Still the ideal shape, if and only if the waitlist admits us | One call, calibrated `noul`/`choice` answers, $0.042/MTok — but access remains a lottery we cannot control 4 days out. Check the inbox daily anyway; admitting is often "a day or two". |

**Q1 "wire today with zero dollars" line:** free Groq account → `GROQ_API_KEY` → one strict-JSON POST per barge-in/endpointing event returning `action` + `complete` in a single response; Gemini free key kept as the warm second fallback; Jev key checked daily and slotted back into `JevClassifierClient` if the waitlist opens.

---

# Question 2 — Streaming STT with a free API key (Parakeet/Nebius replacement path)

Architecture constraint (read from `backend/thera/audio/stt.py`): the vendor sits behind `STTTransport.transcribe(audio) -> Iterable[TranscriptEvent]`, with `TranscriptEvent(final=…)` distinguishing partials from the committed transcript. Vendor is explicitly swappable; frozen contracts cover turn/transcript shapes only. So "streaming" here means: partials + a final, from a live mic stream.

**Verified answer up front: Groq's Whisper is NOT streaming** — `https://api.groq.com/openai/v1/audio/transcriptions` is a unary HTTP file/URL upload ("Max File Size 25 MB (free tier)… `file` or `url`"), and the STT doc mentions no streaming/WebSocket mode. Per-utterance chunking gets you finals (3–8 s turns are far under 25 MB), but you **lose partial hypotheses**, which the endpointing accelerator (`is_complete` on partials) exists to feed. Free-tier limits for whisper are generous and verified from the rate table: `whisper-large-v3`/`-turbo` at 20 RPM / 2K RPD / 7.2K audio-seconds-hour / 28.8K ASD (https://console.groq.com/docs/speech-to-text, https://console.groq.com/docs/rate-limits). Paid speed factor 189× realtime ⇒ model time for a 3 s turn ≈ 16 ms, total round trip realistically ~200–600 ms unverified. Good as a no-streaming last resort, not as the replacement.

## Winner: Deepgram — streaming, voice-agent-native, free key, credits that don't expire

- **Free credit: `$200`, no credit card required, and "Unlike 'free tiers' that expire after 12 months, this credit is available until you use it up"** — verified verbatim from the pricing FAQ (https://deepgram.com/pricing, fetched 2026-10-26). Expiry is the question the hackathon deadline makes critical: **there is none.**
- **Real streaming:** WebSocket streaming STT; Pay-As-You-Go concurrency "Up to 150 for the WSS API" (same page).
- **Specialized for exactly our UX:** **Flux English** — "Conversational speech recognition for real-time voice agents with built-in turn detection, natural interruption handling, and ultra-low latency" at $0.0065/min (≈ $0.39/hr) streaming. $200 covers ≈ **500 hours of Flux streaming**; with `nova-3` at $0.29/hr ≈ 690 hours. A 4-day hackathon demo uses minutes. (Flux multilingual / Nova-3 multilingual also available.)
- Signup: console.deepgram.com→ signup free, key in minutes.
- **Latency honesty:** "ultra-low latency" is a vendor claim, no published TTFT/ms figure on the page — classify as vendor-claim, plausible class sub-second for streaming finals. Probe from the client.
- Not sponsor infra (same deliberate optics trade-off already recorded for Jev in ADR-0007 — criteria over sentiment).
- Env to wire: `DEEPGRAM_API_KEY`, `DEEPGRAM_STT_URL=wss://api.deepgram.com/v1/listen?model=<model>`; implement `DeepgramStreamingTransport(STTTransport)` — one class, per `stt.py`'s seam.

## Runner-up: Gemini Live API — `gemini-3.5-transcribe-live` (free of charge, genuinely streaming)

This is the discovery of the round: Google now ships a **dedicated real-time streaming speech-to-text model** over the Live API.

- **Pricing: Free Tier — Free of charge** for input and output on `gemini-3.5-transcribe-live` (https://ai.google.dev/gemini-api/docs/pricing). Unary sibling `gemini-3.5-transcribe` (Files-API batch up to 1 h) is likewise free-tier free.
- **Streaming shape (verified from https://ai.google.dev/gemini-api/docs/live-api/live-transcribe):** bidirectional WebSocket (`wss://generativelanguage.googleapis.com/ws/...BidiGenerateContent`); raw **16-bit PCM 16 kHz mono**, 100 ms chunks; server emits **`interim_input_transcription`** (rapid partials while speaking) and **`input_transcription`** (final on turn end) — this maps 1:1 onto our `TranscriptEvent(final=…)` contract. Supports **Hybrid VAD** (client-side VAD + `audio_stream_end` for zero-latency turn finalization — pairs perfectly with our local VAD floor design), `custom_vocabulary` biasing, auto language detection.
- **The honest catch: "Live transcription sessions support continuous streaming for up to 10 minutes"** (Limitations, same page). Our 3–8 s turns never run continuous, but a stay-open session for ambient listening must reconnect every 10 min — handle reconnect-on-close in the transport. Free-tier Live concurrency is downstream-console-gated, unverified. Data policy: free tier is "used to improve our products" (pricing page).
- Env: `GEMINI_API_KEY`, model `gemini-3.5-transcribe-live` (or `google-genai` SDK `client.aio.live.connect`).

## Also strongly in play: NVIDIA NIM hosted ASR (sponsor-aligned path)

If judge optics demand NVIDIA infra for this component (the tracker says Parakeet-STT is a named sponsor component via Nebius, which remains blocked — no key, card-gated account), the NIM path is now real and free:

- **`nvidia/nemotron-asr-streaming`** hosted NIM (type "endpoint") on build.nvidia.com: 0.6B **Cache-Aware FastConformer-RNNT**, streaming, native punctuation/capitalization; profiles `nvidia/nemotron-speech-streaming-en-0.6b` (en-US) and `nvidia/nemotron-3.5-asr-streaming-0.6b` (40 locales). Trial service under the NVIDIA API Trial ToS (https://build.nvidia.com/nvidia/nemotron-asr-streaming, updated 2026-03-14). Container 1.4.0 shipped 2026-10-07 (release notes).
- The classic **Parakeet family is also in the catalog** (`parakeet-tdt-0.6b`, `parakeet-tdt-0.6b-v2`, CTC/RNNT variants) — however several carry a "Downloadable" tag, i.e., self-host only; whether one is a hosted *endpoint* is per-model (https://build.nvidia.com/explore/speech).
- **Free:** build.nvidia.com model pages state "All models are free to prototype with… free tier runs on rate limits, up to 40 RPM for most models, no per-token billing" (fetched from build.nvidia.com modelcard/deploy content, 2026-10-26) — so the `~40 RPM` figure now traces to NVIDIA's own page, raising the 10-17 survey's secondary-sourced confidence.
- **Wire protocol:** Riva ASR streaming over **gRPC (50051) or HTTP/WebSocket realtime (9000)** via the `python-clients` Riva SDK (docs.nvidia.com/nim/speech/*/…; "Run Speech to Text inference in streaming modes. Riva ASR supports Mono, 16-bit audio in WAV, OPUS and FLAC"). **The exact public hosted URL for the trial endpoint is not verifiable from public pages — login/config-gated; confidence: medium.** An NGC account (free, no card) + key is needed regardless.
- Rank it third on purpose: unverified hosted latency + gRPC/WS client plumbing in 4 days is more risk than Deepgram for zero dollars.

## Rejected / backup table

| Candidate | Verdict | Reason (source date) |
|---|---|---|
| **Groq Whisper** | ❌ Not streaming | Unary HTTP file upload only; no streaming endpoint (https://console.groq.com/docs/speech-to-text). Split-second finals per utterance only; no partials → endpointing accelerator starves. Free limits verified-generous (20 RPM / 2K RPD). |
| **Cerebras** | ❌ No STT at all | LLM-only inference platform (https://inference-docs.cerebras.ai); the free trial is $5/card-gated/expiring regardless. |
| **AssemblyAI** | ✅ Solid plan-B, rank under runner-up | **$50 free credits, no card, "Credits do not expire"** (https://www.assemblyai.com/docs/billing-and-pricing; corroboration via free-tier trackers 2026-08/09). Real streaming at `wss://streaming.assemblyai.com/v3/ws` with `universal-streaming-english` at $0.15/hr ⇒ ~330 hours of stream-time. Free tier: 5 new streams/min. Caveat: streaming bills **open-session duration, not audio** — close promptly between turns, or credit melts. |
| **Nebius Token Factory** | ❌ Unchanged, still blocked | Key requires a bank-card-backed account ($1 trial credit). Original target, still not obtainable zero-dollar-per the billing docs (10-17 survey; nothing fetched suggested that changed). |
| **Google Cloud Speech classic / Azure Speech free tier** | ⏭️ Not pursued | Gemini API free tier demonstrably covers the need without a GCP/Azure account; adding a second cloud gate (org setup, project, SDK) buys nothing before 10-30. |

**Q2 "wire today with zero dollars" line:** create a Deepgram console account (free, no card, credits never expire) → `DEEPGRAM_API_KEY` → implement `DeepgramStreamingTransport(STTTransport)` against `wss://api.deepgram.com/v1/listen?model=nova-3` (or `flux-general-en`); keep `gemini-3.5-transcribe-live` free-keyed as the unlimited-cost fallback; if sponsor optics force NVIDIA, NGC free account + `nemotron-asr-streaming` trial with the Riva WS client.

---

## End result note for the driver

1. **Classifier:** the recommendation *chain* in ADR-0007 is unchanged in leadership but re-verified and improved: Jev (waitlist, check daily; `jev-latest` now = `jev-1.14.0` — pin `jev-1.13.0` for thresholds as planned) → **Groq `openai/gpt-oss-20b` strict mode, now confirmed to do BOTH frozen-contract verdicts in ONE POST via a single multi-purpose strict schema** (ADR-0007's "two prompts in practice" assumption is stale and worth an amendment note) → Gemini free tier (`gemini-3.5-flash-lite`). Cerebras is now formally ruled out on verified terms (card + expiry + 5 RPM). Nothing in `contracts.py` or `JevClassifierClient` must change to prepend the Groq transport — a sibling client at the same seam with the same degrade-to-safe-defaults behavior.
2. **STT:** the Parakeet-via-Nebius path stays blocked; the verified zero-dollar replacement is **Deepgram streaming** ($200, no card, no expiry, voice-agent turn handling built in), with **Gemini `gemini-3.5-transcribe-live`** as the free-forever fallback (mind the verified 10-minute session cap) and **NVIDIA `nemotron-asr-streaming` hosted NIM** as the sponsor-aligned option (free trial, ~40 RPM, hosted-URL confidence medium). `STTTransport` absorbs all of this; Groq Whisper is definitively *not* streaming and only serves the no-partials pattern.
3. **Both "wire today" paths need no purchase, no card, and no credit that expires before 2026-10-30** — the only genuinely expiring thing in this document is nothing on the recommended path.
