# Hosted semantic classifier options — 2026-11-12

Thera needs caller-defined `abort / steer / enqueue / ignore` decisions and
spoken-thought completeness, without training, at a **$0 cash budget**. Groq
classification is not an approved substitute. This note checks current primary
sources; it supersedes historical access/pricing claims where they conflict.
No authenticated inference was run: **all Thera accuracy and latency remain
unmeasured**.

## Decision

**No inspected service establishes all of free access, both native decision
types, and <100ms hosted latency.** Jev and Fastino GLiDE have the right API
shape, but publish paid input-token pricing without a verified free allowance.
Do not silently turn “very cheap” into “free”, or treat a JSON chat response as
a dedicated classifier.

The actionable $0 signup is **Deepgram** for streaming STT: $200 non-expiring
signup credit, no card required. Its dedicated custom-intent endpoint is also
worth a bounded prototype, but it has no native completeness boolean and no
verified interrupt latency. Credit is finite, so this is a credit-backed release
path with a stop when exhausted, not unlimited free operation. [D1][D2]

If an existing TypeSafe/Fastino account actually exposes free credit, record
its amount, expiry and billing behavior before probing it. Public docs do not
establish those facts. No purchase or paid top-up is recommended here.

## Genuine decision models

| Service | Native capability | Verified cost/access | Latency evidence | Result |
| --- | --- | --- | --- | --- |
| TypeSafe Jev | One request mixes caller-defined Choice and Noul questions; structured probabilities | `jev-1.14.0` and `jev-1.13.0`: $0.042/M input tokens, output free. Get a key at the TypeSafe console; free allowance unverified | Vendor launch page reports **70–500ms end to end**. This is not a Thera measurement or <100ms guarantee | Best established task shape, blocked by unverified $0 access [T1–T4] |
| Fastino GLiDE | One request mixes Choice, Noul and Score; calibrated probability outputs, no generated text to parse | `fastino/GLiDE`: $0.04/M input, $0 output. Signup/key links below; free allowance unverified. Documented 402/403 cover credits/funding/payment restrictions | No numerical latency established in inspected official inference docs. Docs recommend a >=300s HTTP timeout for initialization/retries; this is not normal inference latency | Closest genuine alternative to Jev; not yet a verified free provider [F1–F4] |
| Fastino GLiNER2 / GLiNER 2.5 Decide | Schema-conditioned encoder classification, including custom task labels and confidence; pretrained models available | Hosted GLiNER2 and GLiNER 2.5 Decide are $0.03/M input, $0 output; no published free allowance found | CPU-first claim in source repo, not measured hosted E2E | Actual classifier family, but paid hosted access and completeness behavior remain gaps [F2][F5] |

**Jev:** `POST https://api.typesafe.ai/v1/systemone`,
`Authorization: Bearer <TYPESAFE_API_KEY>`; key page:
<https://console.typesafe.ai/keys>. Current quickstart establishes the key
location, not the old waitlist timing or free trial claims. [T1][T2]

**GLiDE:** create an account at <https://agent.fastino.ai/>, obtain the key at
<https://agent.fastino.ai/api-keys>, use `FASTINO_API_KEY` with
`X-API-Key` on `POST https://api.fastino.ai/v1/systemone`. The maintained
GLiNER2 client also points at `api.fastino.ai`; the former Pioneer domain did
not yield verifiable access/pricing in this investigation. Do not infer a
Pioneer free tier from historical names. [F1][F4][F5]

Both decision APIs accept this general request shape (GLiDE model shown;
this is an integration sketch, not a live-probed payload):

```json
{
  "model": "fastino/GLiDE",
  "state": {
    "running_goal": "Open Firefox and print the invoice",
    "utterance": "Actually use the Chromium window already open"
  },
  "questions": {
    "interrupt": {
      "type": "choice",
      "instructions": "How should the utterance affect the running desktop task?",
      "criteria": {
        "abort": "Cancel the running task",
        "steer": "Redirect or amend the running task",
        "enqueue": "Run a separate task after the running task",
        "ignore": "Backchannel or speech not directed at the task"
      }
    },
    "complete": {
      "type": "noul",
      "instructions": "Is the utterance a finished instruction rather than an unfinished spoken thought?",
      "criteria": {"true": "Finished", "false": "Unfinished"}
    }
  }
}
```

Read `answers.interrupt.choice`, `.probabilities`, `.confidence`, and
`answers.complete.noul`. **Noul is a number in [0,1], not a boolean.** Apply
a validated completeness threshold in the client. GLiDE Choice confidence
is the margin between its two best probabilities; its Noul confidence is
`abs(2 * noul - 1)`. These meanings differ from Jev confidence, so reuse of
existing thresholds needs evaluation. [T3][T4][F3][F4]

## Free hosted alternatives and their limits

| Option | What is actually established | Why it does not establish the full target |
| --- | --- | --- |
| Deepgram custom-intent API | Dedicated text intent endpoint accepts up to 100 caller-defined intents; `custom_intent_mode=strict` restricts returned intents to that list; returns segment intents and confidence [D2][D3] | English only; can return multiple segments/intents; no native `complete` question or guaranteed single 4-way verdict. Model architecture and <100ms E2E not established. Uses finite credit [D1–D3] |
| Hugging Face Inference Providers | Official pricing now lists **Free Users: None** included monthly credits; paid credits or PRO required [H1] | Historical $0.10 monthly free-inference claims no longer apply |
| New HF CPU Basic Space | 2 vCPU / 16GB RAM has no hourly charge, but creating a new Gradio/Docker compute Space requires a paid plan [H2][H3] | “CPU Basic FREE” does not establish free signup/deployment |
| HF ZeroGPU Space | Verified-email personal account **older than 30 days** can host up to **2** ZeroGPU Gradio Spaces free. Existing ZeroGPU Spaces are free to use [H2][H4] | Dynamic allocation, daily usage quota and queues; no <100ms promise. New signup cannot immediately host under that rule. Actual deployment/probe still required |
| LiveKit turn detector | Hosted full audio detector has a monthly development allowance for self-hosted agents; mini runs locally free. Text detector has vendor-reported ~50–160ms per turn [L1] | Completeness only, no four interrupt intents. Full allowance amount not established here; fallback at the Build-plan limit is local. Text timing is not hosted E2E |
| Cohere Classify | Dedicated classification endpoint remains documented but deprecated; current example uses a fine-tuned model [C1] | Not a validated no-training replacement; free evaluation keys do not establish a supported release classifier [C1][C2] |
| OpenRouter Jev Router | Uses Jev to choose a downstream model and reasoning effort [O1] | Fixed model-routing task, not arbitrary interrupt/completeness questions. It does not expose free Jev classification |

A user-owned ZeroGPU deployment of pretrained GLiNER2/GLiDE plus a turn
detector is a possible hosted $0 experiment **if the account qualifies**.
It still requires deployment and cold/warm latency measurement. An unrelated
public demo is not a maintained production API, and GPU allocation time must
be included. No such deployment was created by this research.

For Deepgram's bounded prototype, use:

```text
POST https://api.deepgram.com/v1/read
Authorization: Token <DEEPGRAM_API_KEY>
Body: {"text": "<utterance>"}
Query: intents=true&language=en&custom_intent_mode=strict
       &custom_intent=Cancel%20the%20running%20task
       &custom_intent=Redirect%20the%20running%20task
       &custom_intent=Queue%20a%20separate%20task
       &custom_intent=Backchannel%20or%20unrelated%20speech
```

Read `results.intents.segments[].intents[]` entries containing `intent` and
`confidence_score`. Defining these four descriptions is a proposed test;
the docs do not certify them as Thera labels. Test contextual steering,
backchannels, negatives and unfinished clauses before building an adapter.
Putting `running_goal` in prose could itself receive an intent, so context
handling requires care. [D2][D3]

## Completeness and STT

**Deepgram:** signup at <https://console.deepgram.com/> for a
`DEEPGRAM_API_KEY`. Official pricing says **$200 credit, no expiry, no card
required**, then pay as you go. This is a finite credit, shared with other
Deepgram usage. Flux is a dedicated conversational STT/turn model; its
quickstart reports **~260ms end-of-turn detection** (vendor claim). Crucial
protocol correction: Flux uses `/v2/listen` with `flux-general-en` or
`flux-general-multi`, **not** Nova's `/v1/listen` endpoint. Flux supplies
`EndOfTurn`/`EagerEndOfTurn`; it does not classify arbitrary four-way desktop
interrupts. [D1][D4]

**Google's dedicated STT free tier:** current official pricing lists
`gemini-3.5-transcribe-live` input/output as **free of charge**. Obtain a
`GEMINI_API_KEY` at <https://aistudio.google.com/api-keys>. It streams via
the Live API over WebSockets and emits `interim_input_transcription`
partials and `input_transcription` finals. Sessions last up to **10 minutes**
and need reconnect handling. The documented numeric free quota and Thera
latency were not established here; free-tier content is used to improve
Google's products. This is a real dedicated streaming STT alternative to
finite Deepgram credit, not a four-way intent API. [G1][G2]

**Optional local fallback, preserving the hosted requirement:** pretrained
GLiNER2 offers custom text classification under Apache-2.0. Pipecat Smart
Turn v3.2 uses a Whisper Tiny encoder plus classification head for raw-audio
turn completeness; BSD-2-Clause, 8MB quantized model, vendor-reported as
little as 10ms CPU inference and under 100ms on most cloud instances. It
requires no user training. Those are inference claims, not measured Thera
latency; local use does not fulfill the requested hosted classifier. [F5][P1][P2]

## Next slice and acceptance evidence

1. Obtain a Deepgram key for the already implemented streaming transport,
   or a Google dedicated-STT key for a genuinely recurring free tier. Verify
   actual account limits; do not enable paid billing.
2. If free TypeSafe/Fastino credit is visible, record its terms and probe
   the genuine Choice+Noul API. Otherwise retain an honest provider-unavailable
   state; a Deepgram custom-intent prototype is a narrower experiment.
3. Probe a representative labeled set, including `stop`, task corrections,
   independent next requests, backchannels and incomplete clauses. Report
   confusion/unsafe-abort counts and warm/cold p50/p95/p99 **request-to-verdict**
   plus the real voice-to-first-action path. Include network, queue, model and
   endpointing time. Provider benchmarks do not certify the <1s product goal.

## Primary sources

- **T1:** [TypeSafe quickstart and key setup](https://docs.typesafe.ai/introduction/quickstart)
- **T2:** [TypeSafe model IDs and pricing](https://docs.typesafe.ai/models)
- **T3:** [TypeSafe Choice](https://docs.typesafe.ai/primitives/choice)
- **T4:** [TypeSafe Noul](https://docs.typesafe.ai/primitives/noul) and [official launch latency](https://typesafe.ai/blog/introducing-system-one-models-and-jev)
- **F1:** [Fastino quickstart and key setup](https://docs.fastino.ai/quickstart)
- **F2:** [Fastino pricing](https://docs.fastino.ai/pricing)
- **F3:** [Call GLiDE, responses, error classes and timeout guidance](https://docs.fastino.ai/inference/systemone)
- **F4:** [Fastino OpenAPI schema](https://docs.fastino.ai/openapi.json), [Choice](https://docs.fastino.ai/concepts/glide-choice), [Noul](https://docs.fastino.ai/concepts/glide-noul)
- **F5:** [Maintained GLiNER2 source and examples](https://github.com/fastino-ai/GLiNER2), [API client](https://github.com/fastino-ai/GLiNER2/blob/main/gliner2/api_client.py)
- **H1:** [HF Inference Providers pricing](https://huggingface.co/docs/inference-providers/pricing)
- **H2:** [HF Spaces overview and compute account requirement](https://huggingface.co/docs/hub/spaces-overview)
- **H3:** [HF hardware pricing and 48-hour CPU sleep](https://huggingface.co/docs/hub/spaces-gpus)
- **H4:** [HF ZeroGPU account eligibility, quotas and queues](https://huggingface.co/docs/hub/spaces-zerogpu)
- **L1:** [LiveKit turn detector](https://docs.livekit.io/agents/logic/turns/turn-detector/)
- **C1:** [Cohere Classify reference](https://docs.cohere.com/reference/classify)
- **C2:** [Cohere evaluation and production keys](https://docs.cohere.com/docs/rate-limits)
- **O1:** [OpenRouter Jev Router product](https://openrouter.ai/typesafe/jev-router)
- **D1:** [Deepgram pricing and credit FAQ](https://deepgram.com/pricing)
- **D2:** [Deepgram text intent recognition and custom intents](https://developers.deepgram.com/docs/text-intention-recognition)
- **D3:** [Deepgram Analyze Text schema](https://developers.deepgram.com/reference/analyze-text)
- **D4:** [Deepgram Flux protocol, turn events and latency claim](https://developers.deepgram.com/docs/flux/quickstart)
- **G1:** [Google Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing)
- **G2:** [Google dedicated Live transcription](https://ai.google.dev/gemini-api/docs/live-api/live-transcribe)
- **P1:** [Pipecat Smart Turn source](https://github.com/pipecat-ai/smart-turn)
- **P2:** [Pipecat Smart Turn model card](https://huggingface.co/pipecat-ai/smart-turn-v3)
