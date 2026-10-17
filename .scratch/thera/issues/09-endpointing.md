# 09: Endpointing — VAD floor + semantic classifier accelerator

**Status:** ready
**Blocked by:** 01, 03

**What to build:**

- [ ] Local VAD (~400ms silence) — the hard endpoint that always fires
- [ ] Hosted classifier on partial transcripts (~40ms/chunk) — fires sooner (~350ms) when the thought is complete; suppresses mid-thought firing

Replaces push-to-talk release as the trigger. Decision recorded in `.scratch/thera/open-questions.md` (2026-10-14); classifier-only was rejected.
