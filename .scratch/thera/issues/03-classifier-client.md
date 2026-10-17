# 03: Hosted classifier client (interrupt labels + endpoint completeness)

**Status:** not started — prior attempt produced no artifacts; restart from the vendor shortlist
**Blocked by:** 00

**What to build:**

- [ ] Pick hosted vendor: <100ms, ~free tier, no training; serves BOTH `abort/steer/enqueue/ignore` labelling and the boolean "is this partial thought complete?"
- [ ] `ClassifierClient` implementation behind the frozen contract; one client reused by endpointing (09) and barge-in (10)

Survey notes go in `docs/research/intent-classifier-options.md`. **On the milestone-1 critical path.**
