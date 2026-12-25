# 30: Free planner and working development credentials

Status: in progress
Source: recovered November 12 user messages; `/tmp/thera-session-handoff.md`.

## Behavior

The user cannot obtain Nebius access and has a Groq key in the checkout's
`.env`. Typed goals must use that key without a Nebius account. Exported
configuration takes precedence; stored per-leg BYOK keys remain supported.

## Acceptance

- Groq-backed Tier-1 plans retain the existing validated action/tool contract.
- Planner configuration, key resolution, probe URL and provider UI agree.
- Real sidecar entry loads the checkout `.env` or `THERA_ENV_PATH` safely;
  values are literal, exports win, unreadable files degrade, keys stay redacted.
- Existing explicit empty-key pins and next-turn hot swaps are preserved.
- Public planner, key-store/probe, boot/composition and sidecar-entry seams
  from tickets 1/19/20/27 carry the regression checks.
- Frozen contracts unchanged; backend/Node checks and mypy pass.
- Record a benign live probe separately from hermetic tests, without making
  an unmeasured voice-to-action claim.

Groq remains the historical classifier fallback for this slice. The user's
requested dedicated free Jev-like replacement is a separate release blocker.

## Sources

- [Groq official Python SDK](https://github.com/groq/groq-python): documented
  API-key variable, OpenAI-compatible chat API and `openai/gpt-oss-20b` example.
- [Groq request types](https://github.com/groq/groq-python/blob/main/src/groq/types/chat/completion_create_params.py):
  JSON response mode and supported model identifiers.
- The console documentation host returned HTTP 403 in this environment;
  the official source SDK was fetched successfully. Account model listing
  confirmed `openai/gpt-oss-20b` access (HTTP 200).

## Verification so far

One planning-only request for `https://example.com` succeeded in 605 ms on
this machine. It did not execute an OS action. This is one observation,
not a percentile or voice-to-first-action measurement.

Seven stale mypy suppressions also failed on the unchanged base; removed
without lowering checker strictness. Final whole-suite verification pending.
