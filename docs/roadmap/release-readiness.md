# Release Readiness: Public Alpha and First Beta

**Date:** 2027-01-01
**Evaluated at:** commit `57afdca`, compared with the published [AgentTrial page](https://agenttrial.hamednourhani.de/)
**Status:** Under discussion, one item at a time. Nothing below is implemented yet.

The [Evaluation](#evaluation) is kept in full as it was given; read it together with the [Corrections](#corrections). Progress and decisions go in the [Tracker](#tracker); a locked design decision gets its own [ADR](../decisions/README.md).

## Tracker

| ID | Item | Needed for | Status | Decision |
| --- | --- | --- | --- | --- |
| RR-1 | Fix the install: ship `patterns.yaml` and `percuss.yaml` in the package | Alpha | Fixed | [ADR 0022](../decisions/0022-bundled-defaults-and-local-config.md) |
| RR-2 | Add a licence | Alpha | To discuss | |
| RR-3 | Add CI | Alpha | To discuss | |
| RR-4 | 5-minute demo with a small broken service and no AI key | Alpha | To discuss | |
| RR-5 | Shorten the README and add "What it doesn't do" | Alpha | To discuss | |
| RR-6 | Clear warning about heavy load and the reset command | Alpha | To discuss | |
| RR-7 | Check what going public exposes (commit email, history docs) | Alpha | To discuss | |
| RR-8 | Name and tagline | Alpha | To discuss | |
| RR-9 | Web page | Alpha | To discuss | |
| RR-10 | Speed up the slow tests | Alpha (before CI) | To discuss | |
| RR-11 | Run on 2–3 open source services without tuning in between | Beta | To discuss | |
| RR-12 | Compare with Schemathesis and a plain coding agent ([`BL-24`](backlog.md)) | Beta | To discuss | |
| RR-13 | Re-check duplicates and the last missed fault after [ADR 0020](../decisions/0020-eval7-iteration-5-subresource-repeat-and-refinement-grouping.md) | Beta | Re-check done in Eval #8; 5 duplicates left to discuss | |
| RR-14 | Split `runner.py`, then `orchestrator.py`; remove unused old code | After alpha | To discuss | |
| RR-15 | LinkedIn post: the story from 7 to 13 of 13, including the tuning | With alpha | To discuss | |
| RR-16 | Word the public claims carefully: "blind" and "held-out" fit the first run on a service, not the later tuned runs ([journal](../history/v1-journey-journal.md)) | Alpha | To discuss | |

## Corrections

Found on 2027-01-01, after the evaluation was given. They replace the matching statements below.

- **13 of 13, not 12.** Eval #8 (commit `83c7cad`) was recorded while the evaluation was being written. It found all 13 faults, including the one ADR 0020 targeted.
- **Duplicates went from 16 to 5.** Eval #8 reported 18 findings for 13 real bugs.
- **"4 of 13 in Eval #1" was wrong.** Eval #1 ran against an earlier service and has no score out of 13. The first run on the 13-fault service was Eval #3, with 7 of 13. That is the better hint of what a new user might see, and the post's story is 7 to 13.
- **Still true:** ADRs 0015–0020 were written for faults missed on this same service, so 13 of 13 doesn't show how Percuss does on a new one (RR-11, RR-12).

Scores for every run are in the [Backlog](backlog.md#blind-evaluation-history).

## Evaluation

**Not ready for a beta announcement yet, but close to a public alpha.** I'd fix a short list, publish the repo as `0.1.0a1`, and call it a beta once it has found real bugs in services it wasn't tuned on. The architecture isn't what's blocking you; installation and evidence are.

### Where it stands

- **Strong:** it has hard safety limits, replayable findings, resume and 20 ADRs. All 34 test files pass, and the docs check passes.
- **Your "13" is 12 of 13:** that's Eval #7. The fix for the last fault (ADR 0020) hasn't had a blind evaluation yet.
- **It's no longer a blind result:** you added rules for the faults it missed, then re-ran on the same service. The 4 of 13 in Eval #1 is closer to what a new user might see.
- **Reports are noisy:** Eval #7 had 28 findings for 12 real bugs. The other 16 were duplicates.

### Before the repo goes public

1. **Fix the install.** I built and installed the package, and `percuss run` crashed because `patterns.yaml` isn't included. `percuss.yaml` is missing too.
2. **Add a licence and CI.** The repo has neither.
3. **Add a 5-minute demo** with a small broken service and no AI key, like AgentTrial's quickstart. This matters most for new users.
4. **Shorten the README:** the problem, the demo, a sample finding and "What it doesn't do". Move the ADR codes out; its status is also two ADRs behind.
5. **Warn users clearly:** it sends heavy load and runs your reset command, so use it only on disposable local services.
6. **Check what you'd expose.** A basic scan found no API keys, and `runs/` was never committed. Your commit email and the history docs would become public.

### Before calling it a beta

1. **Run it on 2–3 open source services you didn't write**, with no tuning in between.
2. **Compare it with Schemathesis and a plain coding agent** (BL-24). Your own plan calls this the one thing Percuss must prove, and it hasn't been done.
3. **Re-check duplicates** after ADR 0020.

### Architecture and performance

Don't rewrite before the alpha. Afterwards, split `runner.py` (2,409 lines), then `orchestrator.py` (1,137), and remove the unused old code. The test files took about 10 minutes in total, and one config test alone took 2, so speed those up before adding CI.

### Name

**I'd keep Percuss.** It's short, it says what the tool does, and `percuss` has no PyPI project today. The downside is search: GitHub has about 222 repos with that name, so always pair it with a tagline such as "Find the valid requests that break your API". `faulttrial` is also unused on PyPI if you want an AgentTrial family name. I haven't checked trademarks.

### Web page

Publish a simple page with the alpha: one real finding, the demo and the limits. AgentTrial's page works because it shows experiments and says what it doesn't do. The story from 4 to 12 of 13, including the tuning, would make a good LinkedIn post.

### Open question

Which licence to use; AgentTrial uses MIT.
