# Hosted Classifier Survey — Interrupt Labels + Endpoint Completeness (Ticket 03)

**Date:** 2026-10-17
**Scope:** pick one hosted vendor that serves both (1) the 4-label interrupt classifier `abort / steer / enqueue / ignore` (ticket 10, barge-in) and (2) the boolean "is this partial spoken thought complete?" endpointing accelerator (ticket 09), under the settled criteria: **<100ms service latency, ~0 cost, no training** (`.scratch/thera/open-questions.md`, resolved 2026-10-14). One `ClassifierClient` (frozen in `backend/thera/contracts.py`) is reused by both call sites.

**Method note (2026-10-17):** the built-in web-search tool was unavailable in this session ("cancelled" on every call), so the survey was done via direct fetches of primary doc sites plus targeted secondary sources where vendor pages are login-gated. Every number below carries a source URL and a verified/unverified flag. **No number on this page is invented.**

For context: ADR-0003 originally specified a "Jev-style discrete, non-autoregressive classifier (~30ms single forward pass, local-first)". The settled decision (open-questions, 2026-10-14) replaced *training a local Jev-style head* with *calling a hosted free-tier API*. This survey finds the real thing: **"Jev" is an actual product** — TypeSafe's hosted System-One classifier model — so "Jev-style" stops being an aspiration and becomes a candidate vendor.

---

## TL;DR comparison

| # | Option | Both jobs, one call? | Latency (source) | Price | Free tier / credits | Structured output | Verdict |
|---|---|---|---|---|---|---|---|
| 1 | **Jev (TypeSafe) `jev-latest`** | **Yes** — one call returns any mix of a `choice` (4 labels) and a `noul` (completeness bool), evaluated in parallel | 70–500ms vendor-typical; **~150ms** observed by a third-party voice-agent benchmark (verified, secondary) | $0.042/M **input** tokens; output free | No published free tier; early-access waitlist. At $0.042/MTok a hackathon demo costs ≈ a rounding error | Build-in: `choice` with explicit criteria = the label set; calibrated confidence on every answer | ✅ **Recommendation** |
| 2 | Groq free tier, `openai/gpt-oss-20b` strict JSON schema | Technically yes (schema can carry `label` + `complete`), two prompts needed in practice | Unverified (login-gated); Groq advertises LPU ultra-low latency | $0 free tier | **Yes** — free plan: 30 RPM / 1K RPD / 8K TPM per model (verified) | Strict constrained decoding (`strict: true`) — verified | 🥈 **Runner-up / fallback** |
| 3 | Nebius Token Factory, `meta-llama/Meta-Llama-3.1-8B-Instruct-fast` | Yes via `response_format: json_schema` (verified) | Unverified — public serverless endpoints explicitly have no region/stability guarantee (verified that it's unguaranteed) | $0.03/M in, $0.09/M out (verified, from official docs example); ~0 in practice | $1 trial credit **but a bank card is mandatory at onboarding** (verified) | `json_schema` strict supported | Sponsor-aligned backup if judges demand sponsor infra for this component |
| 4 | NVIDIA NIM hosted (build.nvidia.com, e.g. Nemotron-3.5-Lightning-30B-A3B) | Yes via OpenAI-compatible structured output (capability of the models, verified; cloud-endpoint guided-JSON support **unverified**) | **Unverified** — no published hosted-endpoint latency | Free trial service (verified: governed by NVIDIA API Trial ToS) | Yes — free trial, rate-limited; reported ~40 RPM / ~10K req/day (secondary only) | Structured outputs are part of Lightning post-training (verified) | Sponsor-fit option; latency unverified → fails a criterion today |
| 5 | Together AI serverless (~small instruct) | Yes (JSON mode / structured outputs) | **Unverified** | Per-token, cheap | Small trial credit historically; no published permanent free tier found (**unverified**) | Verified feature exists | Not better than 1–4; drop |
| 6 | Fireworks AI | Yes (structured output) | Unverified | Paid | **$1 trial credit only**; no permanent free tier (verified via billing-FAQ-sourced secondary pages) | Verified | No free tier → fails criterion |
| 7 | HF Inference Providers (`hf-inference` CPU text-classification / zero-shot NLI / GLiNER-style) | No — one pipeline call returns one label set; completeness needs a second call | Unverified (CPU, small models — likely 100ms–1s; no primary source) | Free users get **no** monthly credits; PRO $2/mo; pay-as-you-go beyond | $2/mo on PRO only (verified) | Not schema-based; label enum via pipeline | Excluded: fails both-jobs-in-one-call and cost criteria marginally; latency unverified |
| 8 | GLiNER (zero-shot NER/classifier on CPU) | Same as 7 (its native form is entity extraction) | unverified (locally ~30–50ms reported by community — outside survey scope; anything hosted adds latency) | — | — | — | Excluded: settled decision requires **hosted**; not servable hosted inside budget |

---

## The candidate that found the criteria, not the shortlist: Jev (TypeSafe)

**Why it matters first:** the settled context said "hosted Jev-style classifier". We verified a real, shipping, hosted one exists.

- Product: **Jev**, a "System One" decision model from TypeSafe AI, released 2026-09-15; `jev-1.13.0` is the current stable (`jev-latest`), `jev-1.14.0` released 2026-10-14 as `jev-preview`. — https://docs.typesafe.ai/models (official, primary)
- **It is not an LLM.** It is trained for decisions: you send a `state` (plain text — perfect for an STT transcript) plus any number of typed *questions*; every question is evaluated **in parallel on the same state in one call**. Question primitives: `noul` (boolean probability), `choice` (one of a fixed option set + full probability distribution + confidence), `score`. — https://jevapi.dev (independent reference, facts cross-checked against official docs 2026-09-19); API surface confirmed by official docs
- **Both jobs, one call, by design:** a single `POST https://api.typesafe.ai/v1/systemone` with
  - `interrupt` = `choice`, criteria = `abort` / `steer` / `enqueue` / `ignore` (criteria text is free-form, mirroring ADR-0003 semantics),
  - `complete` = `noul`, "is this partial spoken thought complete?"
  returns both answers with calibrated confidence — "parallel questions add almost no latency" (vendor claim, verified-as-claim). This also delivers exactly the per-answer confidence the Pipeline's `min_confidence` dispatch threshold (opened 2026-10-15) wants.
- Latency: vendor reference **70–500ms typical** (jevapi.dev). Third-party instrumented benchmark in a *voice agent* context measured "**in about 150 ms it returns a label**" for semantic turn detection, and showed interruptions dropped 52%→11% with no task-completion loss (veris.ai, 2026-10-05). Independent digit-backed claim; p50/p99 on *our* call pattern remain **unverified until we benchmark from the client**. The 70–500ms band spans our <100ms budget, so treat <100ms as *typical-case*, not guaranteed — the settled endpointing decision already has the **VAD floor as the hard endpoint** (fires at ~400ms silence regardless), so classifier latency only accelerates, never gates; a slow `ignore` call is a no-op.
- Price: **$42 per billion input tokens = $0.042 per million input tokens; output tokens free** — verified from https://docs.typesafe.ai/models. A 200-token interrupt utterance costs ≈ $0.0000084. An entire hackathon demo is effectively free.
- Cost riders: 64k per-request context (state + all questions) — verified; rate limits per organization (console-gated for exact numbers) — verified-as-claim; **early-access waitlist** for API keys (free to join, "most developers admitted within a day or two" per jevapi.dev) — verified-as-claim, see Unknowns. Python SDK `pip install typesafe-sdk`; Node `@typesafe-ai/sdk`. Not trained on customer data; ZDR on enterprise plans.
- Sponsor fit: **Jev is not a Nebius/NVIDIA product.** This is the one negative. The settled instruction says judge on criteria, not sentiment — but ADR-0007 records the sponsor trade-off explicitly so it is a deliberate choice, not an oversight. The rest of the assistant (Tier 1/2 Nemotron, Parakeet STT) still runs on sponsor infra, which is what the judges will demo.

### Unknowns (marked honestly)
- Exact per-request latency distribution from us (p50/p99) — **unverified**; vendor says 70–500ms typical, third party saw ~150ms. First ticket-03 implementation step is a latency probe from the client seam.
- Free credit amount at console sign-up — **unknown** (not published on the fetched pages; pricing is so low it doesn't matter operationally).
- Chat-oriented features we don't need (long-context header, `score` primitive) untested.

---

## Runner-up: Groq free tier — `openai/gpt-oss-20b` with strict JSON schema

- **Verified** from https://console.groq.com/docs/structured-outputs + https://console.groq.com/docs/rate-limits: the **free plan includes `openai/gpt-oss-20b`** (and 120b and `qwen/qwen3.8-27b`) with **`strict: true` constrained decoding** — 100% schema adherence, token-level guarantee, which is exactly the shape `ClassifierClient` needs (`{"label": "steer", "complete": true}`).
- Free plan limits for `openai/gpt-oss-20b`: **30 RPM / 1K requests/day / 8K TPM / 200K TPD** (verified). That is enough for a live demo (one call per barge-in event + one per endpointing pause check) if we coalesce per-chunk calls; it is the reason this is the fallback and not the primary — endpoint polling can burn 1K RPD quickly on a chatty demo, and interrupt classification during execution can exceed 30 RPM bursts.
- Latency: Groq advertises LPU ultra-low latency (e.g. ~560 tok/s on Llama-3.1-8B-Instant, verified-as-claim), but **no published TTFT/E2E for gpt-oss-20b** — **unverified**. Prompt is ~300 tokens; even slow paths land well inside the 400ms VAD floor, but the <100ms budget is not provable today.
- Notes: `meta-llama/llama-3.1-8b-instant` — the historical ultra-low-latency choice — is **not listed on the 2026 free plan** (model page now carries an "Enterprise" tag; not in the Free Plan Limits table). Pricing for paid usage is login-gated — unverified/omitted rather than fabricated.
- Why not first: strict mode exists but gpt-oss-20b is a 20B MoE *generator* doing classification as generation cost (more moving parts: schema, retry-on-400 in best-effort mode, no calibrated per-question confidence); Jev does both jobs with calibrated confidence in one call designed for exactly this.

## Also sponsor-aligned: Nebius Token Factory small instruct

- `meta-llama/Meta-Llama-3.1-8B-Instruct-fast`, fp8, 131k context, **1200 RPM / 800K TPM** example limits, **$0.03/M prompt · $0.09/M completion** — all verified from the official docs model-list example (https://docs.tokenfactory.nebius.com/api-reference/examples/list-of-models.md).
- `response_format: {"type": "json_schema", strict}` supported across text models (https://docs.tokenfactory.nebius.com/ai-models-inference/json.md) — so one schema `{label: enum[..4], complete: bool, confidence: number}` serves both jobs; the model generates it.
- Constraints worth recording: public serverless endpoints are explicitly **"Global" with no region/stability guarantee** (https://docs.tokenfactory.nebius.com/public-serverless.md) — latency is unverified and unguaranteed; and **onboarding requires a bank card** with only **$1 trial credit for 30 days** (https://docs.tokenfactory.nebius.com/other-capabilities/billing-new.md). The hackathon may issue promo-code credits (the mechanism is verified in the billing doc); actual amount unknown.
- Model churn risk: the Aug 2026 deprecation removed Qwen3-32B and Llama-3.3-70B from serverless (https://docs.tokenfactory.nebius.com/august-2026-deprecation-notice.md); Llama-3.1-8B remains in docs examples but no small-model-table guarantee. Use only already-provisioned Nebius keys (Tier 1/2) rather than betting the classifier path on a second Nebius account.

## Other candidates surveyed

### NVIDIA NIM hosted (build.nvidia.com)
- Catalog now led by `nvidia/nemotron-3.5-lightning-30b-a3b` (30B total / 3B active MoE, Mamba+MoE+Attention hybrid, MTP, NVFP4 4-bit, release 2026-08-11), post-trained explicitly for **structured outputs** and tool use — verified from the model page (https://build.nvidia.com/nvidia/nemotron-3.5-lightning-30b-a3b.md). Serving endpoint is a **free trial service** governed by the NVIDIA API Trial ToS (verified, same page).
- Secondary sources report the trial's shape: no card, OpenAI-compatible endpoint, and rate limits around **40 RPM + ~10,000 requests/day** per model, legacy 1,000-request signup credits disputed as of 2026-09 (https://lanmao.ai/o/nvidia-build-free-tier/, https://costbench.com/software/llm-api-providers/nvidia-nim/free-plan/). **Mark all of that unverified** — the numbers live behind account login.
- Hosted-endpoint latency: **no published number found — unverified**. Structured-output (guided JSON) support on the *cloud* endpoints: unverified (the model is post-trained for structured output; the OpenAI-compatible wrapper's guided-decoding flag is what I could not confirm).
- Fitness: excellent sponsor alignment + free, but with latency and structured-output unknowns it loses to Jev on criteria and to Groq on verification. Keep as a demo-day diversity option.

### Together AI
- Verified: serverless is per-token with no provisioning latency (https://docs.together.ai/docs/serverless/overview.md), structured outputs / JSON mode exist (https://docs.together.ai/docs/inference/chat/structured-outputs.md). A small-task prompt (~300 tokens) means the whole hackathon costs cents even at paid rates.
- Free tier: no permanent free tier found in official docs; historical sign-up credit **unverified** (the specific `free-models` doc page 404s now). Latency unverified. Nothing here beats Groq's verifiably-free strict-JSON path.

### Fireworks AI
- Verified via billing-FAQ-derived secondary pages (mvalentsev.github.io/awesome-free-ai-coding — probe 2026-10-13; pricepertoken.com): **$1 trial credit, no permanent free model tier.** Together with unverified latency: fails the ~0-cost criterion as a primary. Dropped.

### HF Inference Providers (`hf-inference`) + tiny hosted sequence classifiers
- Verified from https://huggingface.co/docs/inference-providers/pricing: **free users get no monthly credits**; PRO ($2/mo) gives $2/mo compute credits; beyond that, pay-as-you-go with **no HF markup**; hf-inference now focuses on **CPU inference — embeddings, text-ranking, text-classification** (their example: a model that takes 10s of GPU compute bills accordingly).
- Zero-shot NLI (e.g. BART-MNLI style) classification on CPU: latency **unverified** (CPU class, likely tens–hundreds of ms per call, but no primary source and it depends on model size/queue).
- **Two-call problem:** one pipeline call yields one label set — the 4-label job and the completeness job need separate calls (same state, no cross-benefit). No calibrated boolean probability attached to the *completeness* question the way `noul` gives it. Fails one-call-both-jobs.

### GLiNER-style zero-shot on CPU
- Included for completeness per the ticket shortlist, then **excluded**: (a) the settled decision requires **hosted** invocation, and GLiNER's advertised strength is CPU-local inference; (b) its native form is entity extraction, so 4-label utterance intent needs an NER-head rework = training, which is explicitly out; (c) any hosted wrapper adds the latency and free-tier problems of HF above. Community-reported local latency (~30–50ms) is real but local — outside our settled constraint and marked **unverified** in any hosted form.

### Post-Jev intent/route classifiers (search follow-ups)
- Searching "Jev voice classifier" and follow-ups surfaced an ecosystem, not a competitor meeting the bar: Taliiq ships Jev Classification as a tool (taliiq.com/blog/classification-tool-jev-live-on-taliiq); Deepgram documents Jev composition patterns (deepgram.com/learn/audio-decision-composition-five-open-source-jev-projects); agent.nexus explains it (agent.nexus/blog/jev-the-model-that-decides); OpenRouter lists Jev in Labs. No other named hosted product claiming Jev-like discrete-classifier latency with a published free tier turned up in this survey. (Several are wrappers/resellers of the same TypeSafe model.)

---

## Recommendation + runner-up

**Recommendation — Jev (TypeSafe), model `jev-latest` (pin to `jev-1.13.0` once thresholds are tuned; they matter for the dispatch-confidence threshold).**
Single most important fact: **one POST returns both the 4-label choice *and* the completeness boolean in parallel, with calibrated confidence, at $0.042/M input tokens and output free** (source: https://docs.typesafe.ai/models — official). It is the only candidate where both jobs are the *product's native primitives* rather than prompt engineering on a text generator. Inputs needed from tickets 09/10 flow straight in: interrupted transcripts → `interruption` question, partial STT deaths → `is_complete` question. It also lowers the risk that ticket 09's accelerator was designed for a VAD floor that always fires — a 150ms-ish classifier comfortably fires before a 400ms VAD endpoint.

**Runner-up — Groq free tier, `openai/gpt-oss-20b`, `strict: true` JSON schema.**
Single most important fact: the **free plan rate-limit table explicitly includes `openai/gpt-oss-20b` with 30 RPM / 1K RPD / 8K TPM** and it's one of the strict-constrained-decoding models (source: https://console.groq.com/docs/rate-limits, https://console.groq.com/docs/structured-outputs — official). Instant switch if (a) the Jev early-access waitlist blocks the API key at demo time, or (b) our measured Jev p99 over a whole demo exceeds acceptable.

**JTBD sanity check:** to get a *live <500ms demo* working with the *fewest moving parts*: the running stack already has a network seam (Tier 1/2 to Nebius) — adding Jev is one more HTTP client plus a waitlist key, whereas Groq is a second OpenAI-compatible client with strict-JSON and a retry-on-429 shim, and Nebius needs a fresh card-backed account for a third key. Jev is one primitive-shaped request; that is why it wins.

**Known open risks to register in the ticket:**
1. Jev API access is early-access (waitlist) — do the signup request **now**, before tickets 09/10 need the client.
2. Latency: verify p50/p99 from the client against the <100ms target before accepting; the veris ~150ms figure is the only decision-path measurement we have.
3. Sponsor-optics trade-off (Jev is not Nebius/NVIDIA) — record it in ADR-0007 as the deliberate outcome of judging on the criteria. If a driver overrules toward sponsor infra, the documented fallback is Nebius Llama-3.1-8B-Instruct-fast with `json_schema` (requires banking setup, so decide before deadline day).
4. ADR-0003 says the classifier gets **transcripts** (STT → text), not audio; both Jev and all listed hosts handle text in. The "single forward pass over audio" in ADR-0003 language is superseded by the settled hosted-text design; contracts.py already carries `classify_interrupt(self, transcript: str)`, so no contract change is needed.
