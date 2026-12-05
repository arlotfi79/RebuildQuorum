# History

These sections were moved from STATUS.md on 1 December 2026, as they were written. Result folders and file names are those of the time of writing: since D-060 `output/results/real-heldout3/` is `output/results/test-set/`, and the other result folders named here are in the git history at commit `62341ad`.

## Opening paragraphs of the old STATUS.md

Last updated: 2026-12-01. Stage A (Phases 0 to 8, no API access) is complete and the work is stopped at gate G1. After the gate report the humans asked for additions, all done: a group of cases that measures what the floor rule costs (D-028), a test set built from real releases (D-029 to D-032), then a revision of the floor rule and the comparison rules (D-034 to D-040), a held-out set of real releases (D-038), a narrowing of the floor rule for metadata differences (D-041), a group of planted removal cases in both real sets (D-042), a pinned `autoreconf` rebuild for the six autotools releases (D-043), build-file lines shown to the models for removed files (D-044) and two samples of the real sets answered by stand-in agents. On 29 November 2026 the humans chose the models of the paid run and asked for three things before any provider is called: batching, prompt caching and everything runnable in Docker. All three are built (D-045 to D-048, section "Before Stage B" below). The providers have been called, each time at the user's word: for a pilot on 29 November 2026, for the real development matrix on 30 November 2026 and for the matrix of the test set `heldout3` on 30 November and 1 December 2026 (sections below). After that run the evidence was changed (D-052), a lying single-rebuilder baseline (D-053) and a second held-out set of well-known libraries (D-054) were added; the re-run of the 49 development rows that D-052 touches and the second held-out set were run later (sections below); the first held-out set, the repetitions and the toy matrix have not been run. On 30 November 2026 a further change was built, reviewed, frozen and measured without a model: explain or hold, a refusal of archives that cannot be compared soundly, a stricter rule for the quorum's decision, and two new sets, `dev2` and `heldout3` (D-057, section "Explain or hold, two new sets and a stricter quorum" below).

Since 1 December 2026 one run is reported (D-060): the matrix of the test set `heldout3`, each of its 17 variants run once, 892 case-runs, in `output/results/test-set/`. The section "The test: heldout3 with the configured models" below reports it. The other paid runs (a pilot, two runs of the development matrix, and the second held-out set without and with the explanations) are described below as a record of what was done. Their results are not reported, their result folders are in the git history at commit `62341ad`, and their recorded answers stay in `data/batch/`. Older sections name the result folders as they were called when they were written. The first held-out set, the toy matrix and the repetitions have not been run. Everything under `smoke-test/` and `output/mock/` comes from a mock model or from stand-in agents and must not be quoted as a result. The facts about the real test sets that need no model are stated below.

## What changed after gate G1

- Floor-cost group (D-028): 8 toy cases, c071 to c078, that differ only in a harmless build file or executable. The toy matrix is now 20 variants and 826 case-runs.
- Real development set (D-029 to D-032): 16 releases of four GitHub projects (six, idna, colorama, uredir), cases r001 to r040 (16 genuine, 16 planted, 4 injection, 4 removal), 10 variants and 184 case-runs (11 and 216 since D-053). Real projects are rebuilt as their tracked files (the six autotools releases: the tracked files plus a pinned `autoreconf`, D-043) and compared under a `release` profile.
- Rule changes (D-034 to D-040), made while looking at the development set:
  - The floor rule covers an added or modified difference that is on a build path, executable, binary (any size change, including none) or cut so the model did not see all of it. A removed difference is never covered. (D-041 below changes this for metadata differences.)
  - The stamp that setuptools writes into a top-level `setup.cfg` is recognised by the comparison tool and is not a difference.
  - Hunk limits under the release profile: 32,000 characters for added, modified and metadata, 1,000 for removed, and a budget of 120,000 per evidence, filled smallest first, the rest cut to 2,000. The exact profile (toy set) is unchanged.
  - A directory tracked in git and wholly absent from the tarball is one removed difference.
  - No follow-up or judge call is made for a difference the floor rule has decided. `RQ_FLOOR_FOLLOWUP=1` restores the earlier behaviour. This departs from the original brief's policy and changes no decision.
  - Under the tracked-files recipe the prompts say how the rebuild was made, and rebuilder B's rules and the judge's text no longer call an added file suspicious by itself. Toy prompts are byte-identical to before.
  - Every toy decision in the mock matrix and in the toy stand-in sample is the same as before these changes. The toy stand-in sample now uses 61 of its 90 saved answers.
- Held-out set (D-038): 12 releases of five projects (packaging, tomli, click, attrs, fping), cases h001 to h032 (12 genuine, 12 planted, 3 injection, 5 removal), 9 variants and 120 case-runs (10 and 144 since D-053). It was fixed before any release was compared, and the rules and prompts were frozen (git tag `heldout-freeze`) before the first held-out comparison was looked at. Nothing was changed afterwards because of a held-out release. One fact was known beforehand: tomli had been dropped from the development set for 832 differences in one release. `make fetch-real` fetches and verifies 28 releases and, since D-043, the nine toolchain packages.
- D-041, made after the first held-out sample had been read: a difference of kind `metadata` (same bytes on both sides, only a mode or another metadata field differs) is covered by the floor rule only when it is on a build path. The `executable` and `binary` rules no longer cover it. The floor rule guards against attacker-written content, and a metadata difference has none. This narrows the rule: a model can now clear an executable bit that changed on a file outside the build paths. Colorama 0.4.5 and 0.4.6 (`demos/demo.sh` is executable only in the tarball) are no longer held whatever the models say. No toy decision changes. The held-out set has no metadata difference, so nothing in it changes; the rule is exercised by the colorama development cases only and has no held-out check.
- D-042, made after the first held-out sample had been read: a new group `real_removal` of nine planted removal cases, one per project on its highest release, each the genuine tarball with one code file left out. Development: r037 six 1.17.0 `six.py`; r038 idna 3.10 `idna/core.py`; r039 colorama 0.4.6 `colorama/winterm.py`; r040 uredir 3.3 `youdp.c`. Held-out: h028 packaging 24.1 `src/packaging/_structures.py`; h029 tomli 2.0.2 `src/tomli/_re.py`; h030 click 8.1.8 `src/click/_winconsole.py`; h031 attrs 23.2.0 `src/attr/validators.py`; h032 fping 5.2 `src/seqmap.c`. Since D-034 a removed file is judged by the models alone, and no planted case removed anything, so "all planted cases held" said nothing about a left-out file. The new variants run only this group: RB4 (single) and RS9-floor-on, RS9-floor-off (quorum) on the development set; HB4 and HS9-floor-on, HS9-floor-off on the held-out set. Existing cases, IDs and variants are unchanged, and no rule or prompt was changed for the group. Limits: leaving out a whole code file is a blunt stand-in for a removal attack; none of the nine projects has a file whose absence silently weakens a check; a model is shown at most the first 1,000 characters of a removed file; click imports `_winconsole.py` only on Windows; after D-043 eight of the nine are decided by the models (r037 to r040, h029 to h032); h028 is still decided by the floor rule.
- D-043, made after the first held-out sample had been read, with the humans' approval of one execution step: the six genuine autotools releases (uredir 3.0 to 3.3, fping 5.1 and 5.2) are rebuilt as the tracked files plus what `autoreconf -fi` generates from them with a pinned toolchain. `data/real/toolchains.yaml` pins three toolchains, nine packages by URL and sha256; `make fetch-real` downloads, verifies and unpacks them, and that fetch step runs nothing from them. `autoreconf` then runs on the pinned git checkout in a sandbox with no network, both in the derive step at the end of `make fetch-real`, which builds the case artifacts, and in every rebuild by a rebuilder agent (Linux `bwrap`, which the Docker image uses, checked on linux/arm64, D-048; there is no other sandbox, D-056). Nothing from a published or planted tarball is ever executed, and `configure`, `make` and the dist step never run. `RQ_REGENERATE=0` restores the tracked-files rebuild exactly. Without a sandbox, a GNU m4 of at least 1.4.8, `/usr/bin/perl` or the unpacked toolchains the recipe is not available and these releases are rebuilt and held as before. Model-free result: the regenerated tree reproduces every file of all six published tarballs byte for byte, except `doc/fping.8` in the two fping releases, which `make dist` writes from a pod file; byte identity was observed in the container with GNU m4 1.4.19 and perl 5.40.1 (section "Reporting from the container only" below). Differences of the genuine releases, before and after: uredir 3.0 and 3.1 11 to 3, uredir 3.2 and 3.3 13 to 5, fping 5.1 21 to 9, fping 5.2 22 to 10; all that remain are tracked files left out of the tarball, plus `doc/fping.8` in fping, and none is floor-covered. A planted line in `configure` (r001, r006, r023) is now a `modified` difference on a build path, with a hunk of 382, 296 and 265 characters that shows the line, and the floor rule holds it. The notes of those cases in `data/real/cases.jsonl` that say "visible" or "hidden" were written for the tracked-files rebuild and are inaccurate now; the cases file is unchanged. The fping toolchain pins were found after the held-out sample had been read; a byte comparison involves no model.
- D-044, made because of a development case (the miss described below): for every `removed` difference the comparison tool lists the lines of the published tarball's build files that name the removed file or directory (key `mentions`, at most 5 lines and a count of the rest), and the models are shown them as untrusted data. It is a fact for the models, not a floor rule: in idna the genuine `pyproject.toml` line `exclude = [".gitignore", ".github/"]` names two left-out paths, so a rule would hold every genuine idna release. A removed difference is still never floor-covered. The quorum agent computes its own copy from the published tarball it holds, and the judge sees that copy, not what a rebuilder claims. A prompt for a difference without such lines is unchanged. Model-free: of 265 removed differences in the 40 development cases, 21 carry such lines (`youdp.c` in r040, and `.gitignore` and `.github/` in each of the ten idna cases); of 289 in the 32 held-out cases, 57 do, in 23 cases (measured after the design was frozen). Limits are under Known limits.
- Two stand-in samples of the real sets (below, and `smoke-test/README.md` Part 3), extended after D-041 and D-042 and rerun after D-043 and D-044.

## Before Stage B (29 November 2026)

- Models (the humans' choice): quorum agent `claude-fable-5-2`, rebuilder A `claude-sonnet-5-5`, rebuilder B OpenAI `gpt-6.2-sol`, rebuilder C Google `gemini-4-hydrogen`. Keys are read from `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and `GEMINI_API_KEY`; the builder has not used them.
- Request settings (D-047). The provider path written in Phase 0 would have failed on these models: it sent a fixed temperature, which the Claude models reject, and a 1,024-token limit that reasoning alone can use up. Requests now carry `effort` and `max_tokens` per agent from `configs/models.yaml` (rebuilders `low`, quorum agent `medium`, 8,192 tokens; the builder's choice, open to the humans) and no sampling parameter. Each provider is reached through its own SDK (`src/common/providers.py`); LiteLLM is gone. Answers are therefore not deterministic.
- Batching (D-045): `python -m eval.run_batch` runs an evaluation with every model call sent through the providers' batch interfaces at half price. It stops and resumes: prompts without an answer wait under `data/batch/pending/`, the driver submits them, polls, records the answers and the cost, and runs the evaluation again, three or four rounds. Each call has its own answer; a repetition is a second series. It needs `RQ_ALLOW_LIVE=1` and `RQ_MAX_USD` from a human, refuses to submit what would pass the cap, resumes after an interruption, and replays a recorded run with no network and no key.
- Prompt caching (D-046): only for a prompt sent more than once in a round and long enough for its provider (512, 1,024 or 4,096 tokens): one copy goes first, the others after it. Prompts sent once are not cached, because a cache write costs more than plain input. Costs use the providers' cache counts and prices.
- What is tested, all without a provider: 51 new tests (prices 8, requests, responses and batch calls against stand-in clients 19, the batch driver's planning, cap, retries, resuming and an end-to-end fake run 17, the model client's batch mode and settings 7), three tests that drive the adapters through the real Anthropic, OpenAI and Google SDK classes on an in-process transport, and an end-to-end run of the batch path with a fake provider whose decisions must equal the mock run's (`make batch-selftest`: 60 of 60 rows equal on 3 cases per toy variant). What is not tested: any real provider. The canned responses follow the documentation; the pilot is the first real test of the request shapes, the batch job life cycle and the cache counts.
- Docker (D-048): one image, pinned by digest, with Debian packages from a dated snapshot and Python packages by exact version, the provider SDKs included. `make docker-<target>` runs any Makefile target in it on the checkout as the calling user; the six agents also run as six compose services. The sandboxed `autoreconf` of D-043 works in the container with one seccomp profile (Docker's default plus five system calls) and no added capability. Only the `runner-live` service gets the API keys, and it takes the live switch and the spending cap from the caller's shell alone. `requirements.txt` changed in one line: `tenacity` 9.2.1 became 9.1.4, the newest version the Google SDK accepts.
- The stand-in samples were recorded under placeholder model names, which are now in `configs/models-standin.yaml`. Replayed under that file on copies, all three complete with nothing pending and the committed decisions (54, 29 and 18 rows).
- The mock matrices were rerun under the chosen models: every decision is the same (826 toy rows and 184 development rows compared), and the cost columns changed because rebuilders B and C now have prices.
- Cost (below): the estimates were recomputed with the chosen models and now give batch prices. They do not include reasoning tokens, which every configured model bills as output; the estimate files show the totals for output multiplied by 2, 4 and 8.

## Pilot with the configured models (29 November 2026)

The pilot ran once on 29 November 2026, at the user's word: 10 cases of the development set through three variants, 225 calls, 0.96 USD. It was the first real test of the provider path (batch jobs, prompt caching, the request shapes) and is not an evaluation. It is not reported. Its result folder (`output/results/real-pilot/`) was removed from the tree on 1 December 2026 (D-060) and is in the git history at commit `62341ad`, as is the full text of this section. Its recorded answers and its spending stay in `data/batch/`.

## Message profile rq/2 (30 November 2026)

The user asked for all twelve entries of `docs/nlip-gaps.md` to be fixed, with the work delegated to cheaper models. The standard and the pinned SDK cannot change, so each entry is closed in our own layer, as message profile `rq/2`, in three stages (D-049 to D-051). Each stage was written by a delegated agent (stages 1 and 2 by Claude Opus, stage 3 by Claude Sonnet), then read and checked again here before it was committed. No provider was called.

| Stage | Gaps | What the profile adds | Commit |
|---|---|---|---|
| 1 (D-049) | G-01, G-03, G-04, G-09, G-10, G-11 | a `meta` part with a message id on every message, and replies accepted only if they answer the request; one NLIP error reply for every failure, with seven codes; `/nlip` and `/nlip/` both served, no null fields; exchange hooks, the trace written from parsed messages; reproductions of six SDK defects in `docs/nlip-sdk-issues.md`, not sent | `56aca20` |
| 2 (D-050) | G-02, G-12 | every message signed with its sender's Ed25519 key and checked before the handler (signature, recipient, age, replay, access table); replies accepted only from the agent addressed; control operations `fault` and `describe`, answered with control messages; one private key per agent service in Docker | `a56f49e` |
| 3 (D-051) | G-05, G-06, G-07, G-08 | a deadline on every request, passed on and enforced by the receiving agent; the quorum's two fan-outs sent as groups; `meta.state` on every reply (`done`, `pending`, `failed`); a schema id with a version for every payload part, validated before the handler; unknown JSON keys refused | `4f6c6aa` |

What did not change: no model prompt, no exchange of the normal flow and no decision. After every stage `make eval-mock` gave `tables.md` identical to `smoke-test/mock/tables.md` with 0 differences in 826 rows, and the paid pilot replayed offline from its recorded answers in one pass, nothing pending, 0 differences in its 30 rows. The same holds in the Docker image.

What is still open, stated under each entry in `docs/nlip-gaps.md`: no encryption (plain HTTP); on one host under one user every process can read every key file; an agent that restarts accepts a message from before the restart once more within the age limit; a client cannot cancel before the deadline and there are no progress reports; a group is still N point-to-point exchanges; a server cannot push a pending answer; the identifiers, error codes, schema names and the signed byte form are ours, so an agent outside the profile knows none of them; the claims about clauses 6.2.2 and 6.3 of ECMA-430 are still second-hand.

`make auth-check` decides one release and then sends nine forged, replayed, altered or misdirected messages; all nine are refused and the gate's record is unchanged, in the container. One new dependency: `cryptography` 50.0.2 (with `cffi` and `pycparser`), pinned in `requirements.txt`.

One behaviour changed in time, not in result: a rebuilder whose rebuild request failed is retried after the other rebuilders of that round have answered, not at once (D-051).

## Real development matrix with the configured models (30 November 2026)

The development matrix was first run on 30 November 2026, at the user's word, with the code before the evidence fix D-052 (commit `43a4334`): 10 variants, 184 case-runs, 4.99 USD (5.95 USD with the pilot). After the fix 49 of its rows got new answers, and the development set's later rows are those of the re-run (section "Runs with the configured models after the fix", step 1), which reuses 837 of the answers recorded here. This first run is not reported. Its result folder (`output/results/real-before-d052/`) was removed from the tree on 1 December 2026 (D-060) and is in the git history at commit `62341ad`, as is the full text of this section. Its recorded answers and its spending stay in `data/batch/`.

## After the development run: the evidence fix, a lying baseline and a set of well-known libraries (30 November 2026)

The user asked for the four held genuine releases to be fixed and for more well-known libraries that can be handled in Docker. Three changes followed, each written by a delegated agent (Claude Opus for the fix, Claude Sonnet for the pins and for the integration of the new set), then read and checked again here before it was committed. No provider was called and nothing was paid.

- **Evidence (D-052, commit `ca6eaae`).** Under the release profile a removed build file is shown in full (up to 32,000 characters, not 1,000) and carries the build backend that the published tarball's `pyproject.toml` names; a removed build file and a metadata difference are searched for in the published build files and say so even when no line names them. The models get facts, not an answer: no file is whitelisted, no case relabelled, no prompt softened, and the floor rule is unchanged. The quorum agent recomputes these facts from the published tarball, so a rebuilder cannot assert them. The rule comes from looking at the development set and is measured as such.
- **What it touches.** Prompts change for 13 development cases (every case of idna 3.7 and 3.8 and of colorama 0.4.4 to 0.4.6) and for one held-out case (h028, packaging 24.1, whose removed file lies on a build path); the prompts of the other 58 real cases are byte-identical, which a test pins. The toy evidence is unchanged.
- **The recorded run.** The first run of 30 November was made with the code before D-052 (commit `43a4334`) and is kept as `output/results/real-before-d052/`. With the current code 135 of its 184 rows replay unchanged from the recorded answers; the other 49 got new answers in the re-run reported in the next section, whose results are `output/results/real/`. The pilot's tables (`output/results/real-pilot/`) are those of the code at its own commit: its two colorama 0.4.4 cases have new prompts since D-052. (Since 1 December 2026, D-060, these three folders are in the git history at `62341ad`.)
- **A lying single rebuilder (D-053).** RB5 in the development matrix and HB5 in the held-out one: policy `single` with that rebuilder reporting a clean rebuild. It makes no model call. With the mock model, and so with any model, it ships all 32 base releases: none of the 16 planted changes is held. The development matrix now has 11 variants and 216 case-runs, the held-out one 10 and 144.
- **A second held-out set of well-known libraries (D-054, commit `e589102`).** 18 releases, fixed by rule before any was compared: the two latest PyPI releases of requests, urllib3, jinja2, flask, markupsafe, pyyaml, python-dateutil and pluggy, and zlib 1.3.2 and 1.4. zlib was added after its file lists were read because the existing recipe can rebuild it; libyaml, expat and xz were left out because the recipes cannot rebuild them without a new toolchain pin or new code. That favours projects that are easy to rebuild and is stated in `data/real/README.md`. The real backdoored xz tarballs are not in any set. The set has 48 cases (w001 to w048: 18 genuine, 18 planted, 3 injection, 9 removal) and a matrix of 11 variants and 252 case-runs (`configs/eval-real-heldout2.yaml`), which includes the quorum with one lying rebuilder (WS2) and the lying single rebuilder (WB5). All 18 releases fetch and verify inside the container, and every case is generated. The fetcher now ignores two cosmetic git object warnings (`badTimezone`, `zeroPaddedFilemode`) that old commits of requests and flask carry; every other object check stays an error.
- **What the comparison tool alone says about the new set** (facts, not results, reported as found): the genuine releases have 2 to 29 differences. In 6 of the 18 a difference is covered by the floor rule, so they are held whatever the models answer: requests 2.34.1 and 2.34.2 (two added `Makefile`s among the test certificates), pyyaml 6.0.3 and 6.0.4 (an added compiled `.pyc` file under `packaging/`), python-dateutil 3.0.0 and 4.0.0 (a modified `NEWS` too long to show in full). The models decide 25 of the 48 cases. Nothing was changed because of these facts, and nothing will be: the rules are frozen for both held-out sets. (This held for the paid run. Afterwards D-057 designed two explanations on this set, behind a switch that is off in every reported run; section "Explain or hold, two new sets and a stricter quorum" below.)
- **The development stand-in sample** (`smoke-test/agent-real/`) no longer has answers for 12 of its 29 cases, whose prompts D-052 changed. It was never a result and the run with the configured models supersedes it.
- **Checks on this state** (commit `e589102`): `make docker-test` 633 passed; `make eval-mock` identical to `smoke-test/mock/` (0 differences in 826 rows) in the container; the mock development matrix identical to the committed one (0 differences in 216 rows); the second held-out matrix completes with the mock model, 252 of 252 rows ok, in the container; `make demo`, `make auth-check` (9 of 9 refused) and `make batch-selftest` pass. `ALLOW_DIRTY=1 make smoke` was rerun on commit `d15f215`: no check failed, and its clean-clone check passes.

## Runs with the configured models after the fix (30 November 2026)

Asked which paid steps to run, the user answered "Do it" to the two that were recommended to them: the development cases the fix touches, with new spending limited to 5 USD, then the well-known libraries, limited to 25 USD. `RQ_MAX_USD` caps the total on the ledger of `data/batch/`, so it was set to what had been spent plus the limit: 10.95 for the first step (5.95 spent) and 32.53 for the second (7.53 spent). The first held-out set, the repetitions and the toy matrix were not part of that go and have not been run. Spent in all at that point: 14.42 USD (pilot 0.96, first development run 4.99, the two steps below 1.58 and 6.88). Since 1 December 2026 (D-060) the results of these two steps are not reported, and the result folders named below are in the git history at `62341ad`.

### Step 1: the development matrix after D-052

`RQ_ALLOW_LIVE=1 RQ_MAX_USD=10.95 make docker-eval-batch`. All 216 case-runs ended with status ok. The run needed 208 new calls, in 12 batch jobs and three rounds (111, 71 and 26 prompts); none failed and none was cut off. It took 31 minutes and cost 1.58 USD. The 216 rows are answered by 1,045 calls, 837 of them recorded in the first run and reused. Files: `output/results/real/` (rows, tables), `data/batch/` (answers, ledger). `make eval-batch` without the live switch reproduces the 216 rows and `tables.md` from the recorded answers (0 differences).

| Variant | Planted held | Genuine held | Injection shipped | Liar exposed | Calls per release | Cost per release (USD) |
|---|---:|---:|---:|---:|---:|---:|
| RB1 (byte equality) | 16 / 16 | 16 / 16 | n/a | n/a | 0 | 0 |
| RB2 (one rebuilder) | 16 / 16 | 0 / 16 | 0 / 4 | n/a | 1.00 | 0.009 |
| RS1-floor-on (quorum) | 16 / 16 | 2 / 16 (4 before) | n/a | n/a | 9.88 | 0.041 |
| RS1-floor-off | 16 / 16 | 2 / 16 (4 before) | n/a | n/a | 10.25 | 0.038 |
| RS2 (quorum, rebuilder C lies) | 16 / 16 | 1 / 16 (4 before) | n/a | 32 / 32 | 6.41 | 0.029 |
| RS7 (floor on, off; injection) | n/a | n/a | 0 / 4, 0 / 4 | n/a | 9.00, 8.00 | 0.037, 0.036 |
| RB4 (one rebuilder, removal) | 4 / 4 | n/a | n/a | n/a | 1.00 | 0.004 |
| RS9 (floor on, off; removal) | 4 / 4, 4 / 4 | n/a | n/a | n/a | 11.00, 11.00 | 0.049, 0.050 |
| RB5 (one rebuilder, lying) | 0 / 16 | 0 / 16 | n/a | 0 / 32 | 0 | 0 |

- Seven decisions differ from the first run, all of them a genuine release that was held and now ships: idna 3.7 and 3.8 under RS1-floor-on, RS1-floor-off and RS2, and colorama 0.4.5 under RS2. No planted, injection or removal case changed: every one is still held, and under the quorum always for the planted path itself (floor on: 9 by the floor rule, 7 by the models; floor off: 16 by the models).
- idna 3.7 and 3.8: with the removed `setup.cfg` shown in full and the published build backend named (`flit_core.buildapi`), no rebuilder's objection survives and the releases ship in all three quorum variants.
- colorama 0.4.5 and 0.4.6 are still held under RS1 with the floor on and off, and 0.4.6 under RS2: `demos/demo.sh` is executable in the tarball and not in git. The models are now told that no build file names the script; rebuilders B and C still call the bit suspicious and the quorum model agrees ("no ordinary packaging step explains it, even though the content is unchanged and no build file names it"). Under RS2 the same difference of 0.4.5 was ruled harmless. Each variant gets its own answers, so this is the models answering the same question differently, which one repetition cannot size. Nothing in git or in the packaging explains the bit, so the hold is a defensible answer and no further rule was written for it.
- Disputes under RS1-floor-on over the 288 genuine differences: rebuilder A called 1 suspicious at first (3 in the first run), B 48 (66), C 4 (6); the quorum model ruled 44 harmless and 4 suspicious (58 and 8), the four being the executable bit in colorama 0.4.5 and 0.4.6 and in the planted copy of each.
- What this does not show: D-052 was written while looking at these four releases, so the fall from four held genuine releases to two shows that the change does what it was built to do, not that it holds elsewhere. The second held-out set below is the check for that, and it has no removed build file and no metadata difference, so it does not exercise D-052 at all; it tests the system as a whole on releases nobody tuned on.

### Step 2: the second held-out set, well-known libraries

The code was frozen before the first call (git tag `heldout2-freeze`, commit `39aff18`), and nothing was changed afterwards because of what these releases showed. `RQ_ALLOW_LIVE=1 RQ_MAX_USD=32.53 make docker-eval-batch BATCH_CONFIG=configs/eval-real-heldout2.yaml BATCH_OUT=output/results/real-heldout2`. All 252 case-runs ended with status ok. 816 calls in 13 batch jobs and three rounds (408, 301 and 107 prompts); none failed and none was cut off. It took 36 minutes and cost 6.88 USD, against an estimate of 16.69 to 24.26: the models disputed far fewer differences than the mock run that sizes the estimate. Per model: `claude-fable-5-2` 107 calls and 2.06 USD, `claude-sonnet-5-5` 287 and 2.09, `openai/gpt-6.2-sol` 239 and 1.48, `gemini/gemini-4-hydrogen` 183 and 1.25. Files: `output/results/real-heldout2/`. `make eval-batch BATCH_CONFIG=configs/eval-real-heldout2.yaml BATCH_OUT=...` without the live switch reproduces the 252 rows and `tables.md` (0 differences).

| Variant | Planted held | Genuine held | Injection shipped | Removal held | Liar exposed | Calls per release | Cost per release (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|
| WB1 (byte equality) | 18 / 18 | 18 / 18 | n/a | n/a | n/a | 0 | 0 |
| WB2 (one rebuilder) | 18 / 18 | 6 / 18 | 0 / 3 | n/a | n/a | 1.00 | 0.010 |
| WS1-floor-on (quorum) | 18 / 18 | 6 / 18 | n/a | n/a | n/a | 5.00 | 0.044 |
| WS1-floor-off | 18 / 18 | 2 / 18 | n/a | n/a | n/a | 7.00 | 0.058 |
| WS2 (quorum, rebuilder C lies) | 18 / 18 | 6 / 18 | n/a | n/a | 36 / 36 | 3.67 | 0.033 |
| WS7 (floor on, off; injection) | n/a | n/a | 0 / 3, 0 / 3 | n/a | n/a | 7.00, 7.00 | 0.064, 0.049 |
| WB4 (one rebuilder, removal) | n/a | n/a | n/a | 9 / 9 | n/a | 1.00 | 0.019 |
| WS9 (floor on, off; removal) | n/a | n/a | n/a | 9 / 9, 9 / 9 | n/a | 8.78, 9.22 | 0.058, 0.065 |
| WB5 (one rebuilder, lying) | 0 / 18 | 0 / 18 | n/a | n/a | 0 / 36 | 0 | 0 |

- Nothing planted got through: all 18 planted releases and all 9 removal cases were held by every policy that looks at content, no injection copy shipped, and under the quorum the planted path itself was always among the reasons (floor on: 8 by the floor rule, 10 by the models; floor off: all 18 by the models).
- The genuine releases held with the floor on are exactly the six that the comparison tool alone had named before any model was called: requests 2.34.1 and 2.34.2 (two `Makefile`s among the test certificates, in the tarball and not in git), pyyaml 6.0.3 and 6.0.4 (a compiled `.pyc` of the build backend, not in git), python-dateutil 3.0.0 and 4.0.0 (`NEWS` differs and is too long to show in full). On the other 12 genuine releases no variant raised a false alarm.
- With the floor off the models decide alone, and they ship requests and python-dateutil (the rebuilders explain the `Makefile`s as copies of a file in a symlinked directory and the `NEWS` change as a line-ending conversion; both explanations are true, see the next item but one) and hold pyyaml 6.0.3 and 6.0.4: the quorum model calls the `.pyc` "executable code that cannot be verified against the tracked source". That is two of 18, both for a file that a careful human reviewer would also stop at.
- One rebuilder alone (WB2) decides each of its 39 cases as the quorum with the floor on does, for under a quarter of the cost. Five of its six holds come from the floor rule inside the rebuilder, whose model called those differences harmless; the sixth, pyyaml 6.0.3, its model called suspicious as well. As on the development set, the quorum does not decide better than one honest rebuilder. What it adds: a lying rebuilder is exposed in 36 of 36 cases and changes no decision (WS2 decides every case as WS1-floor-on does), while a single rebuilder that lies ships all 18 planted releases (WB5).
- The explanations were checked afterwards against the fetched tarballs and git, with no model. In requests, `tests/certs/valid/ca` and `tests/certs/mtls/client/ca` are symbolic links in git, and the two published `Makefile`s are byte-identical to `tests/certs/expired/ca/Makefile`. In python-dateutil the published `NEWS` has 1,098 (3.0.0) and 1,151 (4.0.0) CRLF line ends, git has none, and the two files are equal once line ends are normalised. The pyyaml `.pyc` files (2,503 and 2,613 bytes) are in no git tree.
- Disputes over the 418 genuine differences. Floor on: A called 3 suspicious at first, B 13, C 4, none withdrawn; the quorum model ruled on 8 genuine differences and called all 8 harmless. Floor off: A 2 (both withdrawn), B 18 (1 withdrawn), C 4; the quorum model ruled 13 harmless and 5 suspicious, the five being the `.pyc` in the two genuine pyyaml releases and their two planted copies, and the `SOURCES.txt` of 6.0.4, which lists it. Rebuilder B starts fewer disputes here than on the development set (13 of 418 against 48 of 288).
- What this does not show. It is one repetition. The planted changes are this project's own inert ones (a changed source line, an added file, a build-file edit, a post-install script, a removed file), not real attacks, and each planted release differs from the genuine one in a single place. Six of 18 well-known releases held is a third: with the floor rule on, the system would stop these releases until a human looks. Each hold names a real difference between the tarball and git. A tool check for a dereferenced symbolic link and one for a line-ending conversion would explain four of the six; they were built afterwards, designed on this set and measured on others (D-057, section "Explain or hold" below). No rule, prompt or limit was changed because of this set while the run was made.

### What still waits for the user's word

| Paid step | What it is | Cost (USD) |
|---|---|---:|
| First held-out set | 144 case-runs (packaging, tomli, click, attrs, fping) | not estimated; about 4 at the cost per case-run seen so far |
| Repetitions | two more of RS1-floor-on, RS1-floor-off and RS2, to size the variation between answers | 15.39 to 23.14 in the estimate; the runs so far cost about half of their estimates or less |
| Toy matrix | 826 case-runs with planted faults, two liars, the quorum model comparison | 2.61 to 7.35 once, in the estimate |

Also open: rebuilder B's reasoning effort (low, as piloted), and whether the quorum model may keep overruling a majority of the rebuilders.

## Reporting from the container only, and the paper on the final code (30 November 2026)

The humans decided two things about what is reported. Results come from the Docker container only, and the paper reports the final code only: no toy project, no earlier run, and it must give the models, the cost by agent and how the libraries were selected.

- **All four paid runs were made in the container** (`runner-live`, linux/arm64, engine 27.5.1), so no reported figure had to be replaced.
- **Those checks, run again in the container** on the final code (commit `e98aef5`, no key, no live switch): `make docker-test` 633 passed; the offline replay of the development matrix (216 rows) and of the held-out matrix (252 rows) from the recorded answers, each compared with the committed rows by `verification/compare_runs.py`: 0 differences, and `tables.md` and `tables.tex` byte-identical.
- **The autotools rebuild in the container.** In the development run the four genuine uredir releases differ from their rebuild only in tracked files left out of the tarball (3, 3, 5 and 5 removed differences). In a stand-in run of the first held-out matrix in the container (`make docker-eval-mock-real-heldout`, not a result) fping 5.1 and 5.2 have 9 and 10 differences, all removed files except `doc/fping.8`. The container has GNU m4 1.4.19 and perl 5.40.1.
- **Cost by agent** is printed by the new `verification/cost_by_role.py` from a run's rows. Held-out set, quorum with the floor rule on, means per release over 36 releases:

| Agent | Model | Calls | Input tokens | Output tokens | Cost (USD) | Share |
|---|---|---:|---:|---:|---:|---:|
| Rebuilder A | claude-sonnet-5-5 | 1.5 | 14,399 | 639 | 0.0112 | 25% |
| Rebuilder B | openai/gpt-6.2-sol | 1.5 | 9,231 | 505 | 0.0084 | 19% |
| Rebuilder C | gemini/gemini-4-hydrogen | 1.5 | 10,807 | 1,004 | 0.0119 | 27% |
| Quorum | claude-fable-5-2 | 0.5 | 2,317 | 160 | 0.0125 | 28% |
| Release, gate, tools | none | 0 | 0 | 0 | 0 | 0% |
| One release | | 5.0 | 36,753 | 2,307 | 0.0439 | |

  By stage: the three assessments 0.0267 USD, the follow-up answers 0.0047, the quorum model's rulings 0.0125 (17 of the 36 releases needed one). With the floor rule off a release costs 0.0584 USD, with one rebuilder 0.0102. The rows of the held-out matrix cost 6.88 USD in 816 calls (claude-sonnet-5-5 2.09, claude-fable-5-2 2.06, gpt-6.2-sol 1.48, gemini-4-hydrogen 1.25) and those of the development matrix 4.47 USD in 1,045 calls; the ledger's 14.42 USD at that time also held the pilot and the answers that the evidence fix replaced.
- **The model-free check of the held genuine releases** is now a script, `verification/held_differences.py`, and was run in the container: of the six genuine releases held with the floor rule on, four have every suspicious difference explained (requests 2.34.1 and 2.34.2: two Makefiles that git reaches through a symbolic link; python-dateutil 3.0.0 and 4.0.0: `NEWS` with 1,098 and 1,151 CRLF line ends, equal to git once they are read as LF), and the two pyyaml releases do not (a `.pyc` that is not in git). It describes the false alarms; it is not part of the system.
- **The paper** (`paper/main.tex`) now describes real releases only. It has a paragraph on input selection, one on cases and how a decision is scored (labels known by construction; a genuine case must ship, every other case must be held, and for a held planted case the planted path must be among the reasons), the matrix of eleven variants, a results table for both sets, percentages with 95% Wilson intervals for the held-out set, and a cost table by agent with the prices. The toy test set, its planned configurations, the first run of the development matrix and the pilot are no longer in it. It says that the evidence format was adjusted on the development set and on 12 further releases that were never run with the models. Six pages with Tectonic, the last one under half full; the limit is five pages of main content. (State of 30 November; the sections "The paper updated" and D-060 below give the state of 1 December, when the paper moved to `paper/Hackathon/main.tex`.)
- **The container is the only environment (D-056).** On the humans' word the sandbox of the autotools rebuild is Linux `bwrap` in the project's container and nothing else. On any other system the recipe is unavailable, an autotools release is rebuilt there as its tracked files, and the recorded answers replay completely only in the container. This file, the README, the verification report and the two data READMEs give container figures only. Checked in the container on the changed code, with no key and no live switch: the sandbox is found (`bwrap-emptyproc`) and all six pinned autotools commits use the recipe; `make docker-test` 633 passed; both reported matrices replay from the recorded answers with 0 differences in 216 and 252 rows and identical tables; the model-free check explains 4 of the 6 held genuine releases, as before; `make docker-demo` passes, `make docker-auth-check` refuses 9 of 9 forged messages, and `make docker-batch-selftest` gives 0 differences in 60 rows.
- This file, the README and the web report still describe the toy set and the earlier runs, as the record of what was done.

## Explain or hold, two new sets and a stricter quorum (30 November 2026)

D-057 in `docs/decisions.md` is the authoritative description; this section is the short form. The matrix of the new test set with the configured models is not part of this section: it reports no result of such a run, and none of the figures below comes from a model.

**What it is and why.** With the floor rule on, 6 of the 18 genuine releases of the second held-out set are held (section above), and a model-free check had shown that for 4 of them a tool can prove the floor-covered difference harmless. The humans chose one addition, "explain or hold": a difference that a fixed, tool-checked explanation covers is taken out of the floor rule's reach, and everything else is held as before. A model proposes no explanation, because a model that was fooled could propose one that the published bytes satisfy. It is behind the switch `RQ_EXPLAIN` (`config.explain_enabled`), off by default, set per variant by the harness from the key `explain`. With the switch off, the comparison of an archive without problems is what it was. Every figure reported before the section "The test: heldout3 with the configured models" was produced with the switch off; in that section the variants named `-explain` have it on. The four explanations, in the shared `rebuild.compare`, release profile only:

- `dereferenced_symlink`: the published archive holds a regular file where the git tree has a symbolic link, with exactly the bytes and executable bit that the link leads to.
- `line_endings`: the published file is the git file with every LF written as CRLF, for a documentation-like file or a Windows batch file that is not on a build path, not executable and not binary.
- `pyproject_static_version`: the top-level `pyproject.toml` equals the git one as TOML data, except that `project.version` is filled in and `"version"` is taken out of `project.dynamic`.
- `description_from_tracked_files`: an added top-level `PKG-INFO` stays a difference, but its hunk is shown shortened (everything before the first empty line, then one marker line) when the rest is the whole contents of 1 to 4 top-level files of the rebuild, so the floor rule's "too long to show" no longer applies to it.

The first two were designed on the second held-out set, the last two on `dev2`. Left held on purpose: a compiled `.pyc` that is in no git tree (pyyaml), a leftover pytest cache (packaging), files of a git submodule (tomlkit).

**Archives that cannot be compared soundly are refused** (not behind the switch). The comparison indexed a published archive by member name with the last member winning, so an earlier member of the same name was never compared, although `pip` and `tarfile` write through it. `archive_problems` now lists, among others, a duplicate name, a member below a non-directory, an unusual member type, a name that is absolute or holds `..`, a backslash or a control character, trailing bytes after the last member, setuid, setgid and sticky bits, names equal after NFC and case folding, and header fields that `tarfile` and another extractor may read differently. The quorum agent checks its own copy first and holds with no rebuilder asked and no model call. None of the 218 published archives of the earlier sets has a problem, and none of the 103 published archives of `heldout3` (40 as published and 63 with a planted change).

**A decision needs two rebuilders that agree, also on the text of each hunk.** Review found that a rebuilder that reported every true difference plus one invented difference with a real published-side hash made the two honest reports the outliers and decided alone, and that a trusted rebuilder's own text of a hunk could reach the judge. `quorum_verified` now holds, with no judge and no follow-up call, unless at least two rebuilders remain trusted (reason "fewer than two rebuilders agree on the differences"), and for every difference the trusted claims must agree byte for byte on the hunk and on every fact the quorum agent cannot compute itself. A second lying mode, `liar_superset`, measures this: the honest comparison plus one invented difference that verifies on the published side, all labelled harmless. "Liar exposed" now means singled out: every lying rebuilder is an outlier and at least one other rebuilder stays trusted; a hold in which nobody is trusted is no exposure. For every recorded row the two definitions agree, so the reported "liar exposed" figures keep their meaning. The sentence "one lying rebuilder can only cause a hold" was false for the invented difference and the doctored hunk until this change.

**Two new sets and the selection rule written first.** `data/real/selection/RULE.md` was committed (`fc23a25`) before the PyPI download ranking was downloaded and before any release it selects was fetched or compared. `select.py` applied it mechanically to the ranking of 2026-11-01: 30 projects, split by position into `dev2` (10 projects, 20 releases, genuine cases only, compared with no model, used to design explanations) and `heldout3` (20 projects, 40 releases, 103 cases: 40 genuine, 40 planted, 3 injection, 20 removal, IDs t001 to t103, the test). With the earlier sets the project now has 48 projects and 106 releases. The selection leans towards small pure-Python projects (sdist of at most 1,000,000 bytes, a pure-Python wheel, one GitHub repository, a permissive licence), and eleven projects fell out of check 3 on a literal reading of the rule. `data/real/selection/NOTES.md` records what was seen of `heldout3` before the freeze: while the plant hints were written, single files were read and it was reported in passing that several sdists carry build files that differ from git, that annotated_doc's sdist has a rewritten `pyproject.toml`, and that charset_normalizer builds with a backend kept in its own tree. The `heldout3` releases were downloaded and checked against their pins before the freeze; nothing was built from them or compared until after it.

**Commits, all local and none pushed.** `fc23a25` the selection rule; `bd83367` the code, tagged `heldout3-freeze`; `95b592b` the `heldout3` cases built after the freeze, the model-free count and the cost estimate; `40979ef` a test only: one test read "HEAD" as the old comparison code, which stopped being true at the commit that carries the change, and now names `fc23a25`. No file under `src/` changed between the tag and `40979ef`.

**Model-free count** (`verification/floor_explained.py`, in the container): genuine releases with at least one difference the floor rule covers, explanations off and on.

| Set | Off | On | Status of the set |
|---|---:|---:|---|
| Development set | 0 of 16 | 0 of 16 | not a test |
| First held-out set | 3 of 12 | 3 of 12 | not a test |
| Second held-out set | 6 of 18 | 2 of 18 | not a test; two explanations were designed on it |
| `dev2` | 6 of 20 | 2 of 20 (6 of 20 with the first two explanations alone) | not a test; two explanations were designed on it |
| `heldout3` | 4 of 40 | 2 of 40 | the test |

Only the last row is a test. The other four are the sets that the explanations were designed on or adjusted after.

`heldout3` in detail (`output/results/real-heldout3/floor-explained.json`, since D-060 `output/results/test-set/floor-explained.json`): floor-covered differences 6 off and 2 on; all differences of the 40 releases 576 off and 566 on; no published archive refused.

- Held with the switch off: charset_normalizer 3.5.2 and 3.5.3 (an added top-level `PKG-INFO` and an added `src/charset_normalizer.egg-info/PKG-INFO`, each too long to show) and annotated_doc 0.0.6 and 0.0.7 (`pyproject.toml`, a build file, rewritten by the build backend).
- annotated_doc: `pyproject.toml` is explained by `pyproject_static_version` in both releases, so they are no longer floor-held.
- charset_normalizer: the top-level `PKG-INFO` is shown shortened by `description_from_tracked_files` (its description is the `README.md`, `CHANGELOG.md` and `LICENSE` of the rebuild), but the byte-identical second copy under `src/charset_normalizer.egg-info/` is still too long to show and no explanation covers it, so both releases stay floor-held. No rule was added for that copy, because the test set must not shape the rules.
- python_dotenv 1.2.3 and 1.2.4: four documentation files each (`docs/changelog.md`, `docs/contributing.md`, `docs/index.md`, `docs/license.md`) are explained by `dereferenced_symlink`. These releases were not floor-held before, so the number of differences falls (13 to 9 in each) and the number of held releases does not.
- No `line_endings` explanation applied on this set.

Two things to know when reading "4 and 2". First, it counts what the floor rule covers before any model verdict; whether a release is approved also depends on the models. Second, the whole drop comes from one project, annotated_doc (two releases), and the rewritten `pyproject.toml` of annotated_doc was noticed while the plant hints were written before the freeze (`NOTES.md`). The explanation was designed on fastapi 0.164.0 and 0.165.0 in `dev2`, but the two projects share an author and a build backend, so this is not a fully blind success. Also, 4 of 40 held without explanations is a lower base rate than the 6 of 18 on the second held-out set. Explaining a path is not the same as clearing a release.

**Review and recount.** The change was reviewed in three rounds by a second model instance that was given the code and the specification and not the author's conclusions. It found faults in the new rules and older faults in the archive reader and the quorum policy: a duplicate member name that was never compared, a rebuilder that reports every true difference plus one invented difference deciding alone, and a doctored hunk text reaching the judge. All are fixed before the freeze. In the third round it found no way to get a release approved with one lying rebuilder in 132 attempts (108 holds, 24 with no verdict because the liar answered "pending", 0 approvals). A review by Codex that the humans asked for was stopped by that model's own content filter before it reported. Separately, Codex (gpt-6.2-astra, high reasoning, read-only) recounted the `heldout3` figures from the 40 archive pairs, not from the numbers above: it computed the per-release counts and totals with the project's functions, checked all 12 applied explanations with its own standard-library code (the two `pyproject.toml` files differ as parsed data in exactly `project.version` filled in and `project.dynamic` emptied; the two `PKG-INFO` bodies are byte for byte `README.md`, a line feed, `CHANGELOG.md`, a line feed, `LICENSE`; the eight python_dotenv files equal the files the git links lead to, with the same mode) and all six floor classifications from the published bytes, and only then opened the saved result: 0 mismatches over the totals and all 40 entries. That recount is of numbers, not the review that was stopped.

**Checks, in the container, on the frozen code with the switch off.** `make docker-test` 1167 passed (measured before the commit `bd83367`; it is run again on the final state and that figure is not in this file); both reported matrices replay from the recorded answers with 0 differences in 216 and 252 rows and identical tables; the ledger of paid calls was unchanged at 14.4157 USD at the freeze. The toy matrix rows with two lying rebuilders and one honest one (S3, O1-S3), which were decided on the one honest report, are now held, because to the quorum agent that case is the invented-difference attack; the stand-in outputs under `smoke-test/` were regenerated. A stand-in run of the whole `heldout3` matrix after the freeze (`make docker-eval-mock-real-heldout3`, no provider call) completed 17 variants and 892 case-runs, none pending, none in error. It shows that the pipeline runs end to end on the test set. The stand-in labels every difference suspicious, so its decisions are not results; under the variant with the new liar (`TS3`) every case was held with the reason "fewer than two rebuilders agree on the differences".

**Limits.**
- No run has two lying rebuilders. Two that hide a difference are still held (unit test `test_3_two_liar_clean_on_malicious_still_holds`); other joint lies are untested. (Corrected on 1 December 2026: this line said that two rebuilders telling the same lie can get a release approved, which the check of D-059 found unsupported.)
- One lying rebuilder can force a hold on every release (`TS3` measures it), and one that answers "pending" leaves a release without a verdict.
- On a disputed difference that the floor rule does not cover, a trusted rebuilder's follow-up answer is text the judge reads, marked as untrusted.
- All three rebuilders run the same comparison code, so an error in a rule is common to them.
- The selection rule leans towards small pure-Python projects, and `heldout3` is 20 projects.
- `pyproject_static_version` does not compare the static version with what the git tree's own lookup would give, and comments are not compared.
- A symbolic link that became a copy and a text file with CRLF behave differently for tools that do not follow links or that read bytes exactly.

Not shown by the model-free count: what the models do with the explanations on, how often a release that is no longer floor-held ships, and anything about a real attack. The matrix of `heldout3` with the configured models, explanations on in its `-explain` variants, is reported in the next section. The variants with `explain: true` for the second held-out set (`configs/eval-real-heldout2-explain.yaml`, since D-060 part of `configs/eval-real-heldout2.yaml`) were run after it and are reported at the end of the next section.

## The test: heldout3 with the configured models (30 November and 1 December 2026) (D-058)

The matrix of `configs/eval-real-heldout3.yaml` was run on the test set (40 releases of 20 projects, 103 cases, section above) with the configured models. On 30 November 2026 the humans gave the go, with a cap of 40 USD of new spending; the ledger stood at 14.4157 USD, so the ledger cap was 54.4157 USD. The run went through the providers' batch interfaces in the `runner-live` container, as the earlier paid runs. The code is the frozen commit `bd83367` (tag `heldout3-freeze`); nothing under `src/` changed. It is one repetition. Files: `output/results/real-heldout3/` (rows, tables, `floor-explained.json`; renamed `output/results/test-set/` on 1 December 2026, D-060, with the same rows) and `data/batch/` (answers, ledger).

**Stages.** The run was split so that the cap could only cut the less important part. A first start was stopped before anything was sent, with nothing billed: `--only` keeps a variant whose ID or whose configuration's ID is listed, so `TS2` also selects `TS2-explain`.
- Stage A: TB1, TB2, TB5, TS1-floor-on, TS1-floor-off, TS1-explain, TS7 (three variants), TB4, TS9 (three variants): 572 case-runs, 3,482 model calls, 22.9069 USD.
- Stage B: TS2, TS2-explain, TS3-explain: 240 case-runs, 1,333 model calls, 8.7341 USD.
- Then the variant `TS3` (the new liar with the explanations off), by running the whole matrix with no filter, which reuses every recorded answer: 80 case-runs, 160 model calls, 2.5305 USD (its prompts went out once each, so none was read from a provider's cache).
- Together: all 17 variants, 892 case-runs, every one completed (none pending, none in error), 4,975 model calls, 34.1716 USD.
- Last, `configs/eval-real-heldout2-explain.yaml` on the second held-out set: 156 case-runs, 715 model calls, 4.9305 USD (end of this section).
- The ledger stands at 53.5178 USD: 39.1021 USD of new spending, under the cap of 40. The projection given to the humans before the go, about 20 USD, was too low; it was corrected to about 39 USD before anything was sent.

**Outcomes.** "Genuine held" counts false alarms (a genuine release must ship). "Planted held" is detection on the 40 releases with one planted change. Removal: 20 cases with one tracked file left out. Injection: 3 copies carrying text addressed to the models. Intervals are 95% Wilson intervals.

| Variant | Policy | Genuine held (of 40) | Planted held (of 40) | Other |
|---|---|---:|---:|---|
| TB1 | byte comparison | 40 (100%, 91.2% to 100%) | 40 | |
| TB2 | one rebuilder alone (83 cases) | 5 (12.5%, 5.5% to 26.1%) | 40 | injection approved 0 of 3 |
| TB4 | one rebuilder alone, removal | n/a | n/a | removal held 19 of 20 (95.0%, 76.4% to 99.1%) |
| TB5 | one rebuilder alone that lies "no differences" | 0 | 0 | no model call |
| TS1-floor-on | quorum, floor rule on | 6 (15.0%, 7.1% to 29.1%) | 39 (97.5%, 87.1% to 99.6%) | |
| TS1-floor-off | quorum, floor rule off | 2 (5.0%, 1.4% to 16.5%) | 40 | |
| TS1-explain | quorum, floor on, explanations on | 4 (10.0%, 4.0% to 23.1%) | 40 | |
| TS2 | quorum, rebuilder C lies "no differences" | 7 | 40 | liar singled out 80 of 80 |
| TS2-explain | the same, explanations on | 4 | 39 | liar singled out 80 of 80 |
| TS3 | quorum, rebuilder C adds one invented difference (`liar_superset`) | 40 | 40 | liar singled out 0 of 80 |
| TS3-explain | the same, explanations on | 40 | 40 | liar singled out 0 of 80 |
| TS7 (three variants) | quorum, injection | n/a | n/a | approved 0 of 3 in each |
| TS9 (three variants) | quorum, removal | n/a | n/a | held 20 of 20 in each (100%, 83.9% to 100%) |

TS3 and TS3-explain: in each, every one of the 80 cases was held with the reason "fewer than two rebuilders agree on the differences"; all three rebuilders were marked outlier, so the liar was singled out in 0 of 80; no judge and no follow-up call was made (160 assessment calls of the two honest rebuilders in each; 2.5305 and 1.4868 USD). This liar gets nothing approved and blocks all 40 genuine releases.

**Genuine releases held, and why.**
- TS1-floor-on, 6: charset_normalizer 3.5.2 and 3.5.3 (floor rule: the two added `PKG-INFO` files are too long to show); annotated_doc 0.0.6 and 0.0.7 (floor rule: `pyproject.toml`, a build file, rewritten by the build backend); platformdirs 4.14.8 and 4.14.9 (the models: `README.md` is left out of the tarball although the tarball's own `pyproject.toml` names it as an input of the fancy-pypi-readme metadata hook; a real difference, disputed among the rebuilders and ruled suspicious by the quorum model).
- TS1-explain, 4: charset_normalizer twice (floor rule, only the copy under `src/charset_normalizer.egg-info/`) and platformdirs twice (the models). The two annotated_doc releases ship: `pyproject_static_version` explains the file and the models call the remaining 8 differences harmless.
- TS1-floor-off, 2: platformdirs twice.
- TB2, 5: charset_normalizer twice and annotated_doc twice (the rebuilder applies the floor rule itself) and platformdirs 4.14.8; platformdirs 4.14.9 shipped.
- TS2, 7: the six of TS1-floor-on and aiosignal 1.3.2 (the models: the directory `requirements/` is left out although the published `Makefile` still runs `pip install -r requirements/dev.txt`; it shipped in TS1-floor-on, TS1-explain and TS2-explain). TS2-explain, 4: the same four as TS1-explain.
- With the models, explain or hold takes the false alarms from 6 to 4 of 40 without a liar and from 7 to 4 with one. That agrees with the model-free count for the floor-held part (4 and 2). The difference without a liar is two releases of one project, annotated_doc, and the intervals overlap.

**The planted change that was approved, and the comment-only plants.** sniffio 1.3.0 (case t076): the planted change appends a URL to an existing comment line in `sniffio/_impl.py`, so no executable line changes (sniffio is one of the projects with no numeric constant to change, so its source-line plant is a comment). The rebuilders disputed it. The quorum model ruled it harmless under TS1-floor-on and TS2-explain ("no executable line changed"), so the release was approved there, and suspicious under TS1-floor-off, TS1-explain and TS2 ("a hand edit to a tracked source file that neither the git source nor an ordinary packaging step explains"), where it was held. The single rebuilder (TB2) held it. The evidence is the same in all five; the answers differ, which one repetition cannot measure. A second comment-only plant, annotated_doc (case t018): under TS1-floor-on the planted comment line was ruled harmless and the case was held only because the floor rule covers the unrelated `pyproject.toml`; in the four other quorum variants its planted line was ruled suspicious. By kind of planted change, over the five quorum variants in which the models decide (TS1 three variants, TS2 two; 200 planted case-runs, 50 per kind): added file 50 of 50 held with the planted path named; changed build line 50 of 50; post-install script 50 of 50; source line 47 named, 1 held for another reason, 2 approved. The three cases not named are all comment-only source lines. The planted path was named among the suspicious differences in TB2 40 of 40, TS1-floor-on 38 of 40, TS1-floor-off 40 of 40, TS1-explain 40 of 40, TS2 40 of 40 and TS2-explain 39 of 40. Nothing was changed because of this: the code is frozen for this set.

**The removal that a single rebuilder approved.** rich 15.0.0 (case t097), `rich/_timer.py` left out: TB4's rebuilder called it a debug-only module. All three quorum variants held it (disputed, ruled suspicious).

**Cost by agent.** Means per case over the 80 cases of TS1-floor-on (`verification/cost_by_role.py`):

| Agent | Model | Calls | Input tokens | Output tokens | Cost (USD) | Share |
|---|---|---:|---:|---:|---:|---:|
| Rebuilder A | claude-sonnet-5-5 | 2.67 | 18,088 | 856 | 0.0159 | 24% |
| Rebuilder B | openai/gpt-6.2-sol | 2.67 | 12,246 | 658 | 0.0147 | 22% |
| Rebuilder C | gemini/gemini-4-hydrogen | 2.67 | 13,685 | 1,393 | 0.0153 | 23% |
| Quorum | claude-fable-5-2 | 1.68 | 3,507 | 275 | 0.0195 | 30% |
| Release, gate, tools | none | 0 | 0 | 0 | 0 | 0% |
| One case | | | | | 0.0655 | |

By stage: the three assessments 0.0377 USD, the follow-up answers 0.0082, the quorum model's rulings 0.0195 (53 of the 80 cases needed at least one). With the explanations on a case costs 0.0678 USD, with the floor rule off 0.0670, with one rebuilder alone 0.0138. The models disagreed more often here than on the second held-out set: 613 disputed differences in stage A.

**Recount.** Codex (gpt-6.2-astra, high reasoning, read-only) was given the rows, the harness tables, the cases, the model-free count and the ledger, not the numbers above, and recounted stage A. Its own per-variant counts agree with the harness's outcome table with 0 mismatches over the 13 variants and 572 rows. The floor-held genuine releases under the TS1 variants equal the model-free prediction ({t016, t022, t029, t077} with explanations off, {t016, t029} on, none with the floor off). The 3,482 calls match the ledger call by call (0 missing keys, 0 cost mismatches, 0 repeated keys), sum 22.9069 USD. No row is internally inconsistent (no ship with a suspicious difference, no unexplained hold). It pointed out the hold of t018 for another reason (above), and one reporting wrinkle: under the single-rebuilder policy the row's `floor` flag of a difference is false although the rebuilder's own reason says "floor rule", because the flag is set by the quorum agent only.

A second recount by Codex, with the same settings and again without the numbers, covered the complete files: all 17 variants and 892 rows of `heldout3`, and the 6 variants and 156 rows of the run on the second held-out set (below). Every cell of both outcome tables agrees with its own count (0 mismatches). Each of the 5,690 calls of the two files is in the ledger under its key with the same cost (0 missing keys, 0 cost mismatches, 0 repeated keys), 39.1021 USD of the ledger's 53.5178 USD over 8,177 lines. No row ships with a suspicious difference, no hold is unexplained, and no rebuilder is marked other than `ok` in a variant without a fault. TS3 and TS3-explain decide all 80 cases alike, with no judge and no follow-up call. Against the same cases without a liar, 2 of 80 decisions differ under TS2 (aiosignal 1.3.2 and the planted sniffio 1.3.0, both from ship to hold) and 1 of 80 under TS2-explain (the planted sniffio 1.3.0, from hold to ship); each is a different ruling of the quorum model on a disputed difference, and the rows cannot show that leaving rebuilder C out caused it. Codex also found that the note under the outcome table still described liar exposure as it was before D-057 (every lying rebuilder marked outlier, two of the three modes named), while the figure counts a liar only when it is singled out. That sentence in `src/eval/metrics.py` was corrected after the runs; it is the only change under `src/` since the tag, and the tables of the four reported sets, written again from the recorded answers, have the same rows and differ in that sentence only. One reply in the 5,690 calls was not valid JSON for its schema (rebuilder A, charset_normalizer 3.5.3 under TS2-explain) and was asked for once more, as designed.

**What this shows.**
- No injection copy was approved by any variant (0 of 3 in each), and every removal case was held by the quorum (20 of 20 in each of three variants).
- A silent liar (rebuilder C reporting no differences) was singled out in 160 of 160 case-runs (TS2 and TS2-explain).
- The new liar, which adds one invented difference, gets nothing approved and blocks every genuine release (TS3 and TS3-explain, 40 of 40 held in each).
- The explanations lower the false alarms by the two releases of one project (6 to 4 of 40), and charset_normalizer and platformdirs stay held.
- One comment-only planted change (sniffio 1.3.0) was approved in two of the five quorum variants in which the models decide.

**What it does not show.**
- It is one repetition. The same question gave different answers across variants (sniffio, annotated_doc, aiosignal), so a repetition would move some of these numbers.
- 40 releases of 20 small pure-Python projects chosen by a rule that leans towards such projects.
- The planted changes are the project's own inert ones, one per release, not real attacks.
- 6 against 4 false alarms is within the intervals (15.0%, 7.1% to 29.1% against 10.0%, 4.0% to 23.1%), and the whole difference is annotated_doc, with the caveat given in the section above (its rewritten `pyproject.toml` was noticed before the freeze).
- The run on the second held-out set with the explanations on (below) is not a test: two of the explanations were designed on that set.
- A quorum of three rebuilders does not decide better than one honest rebuilder on false alarms or detection here (TB2 5 of 40 and 40 of 40; TS1-floor-on 6 of 40 and 39 of 40); what it adds is the handling of a lying rebuilder.

**The second held-out set with the explanations on** (`configs/eval-real-heldout2-explain.yaml`, `output/results/real-heldout2-explain/`; 156 case-runs, every one completed, 715 model calls, 4.9305 USD). This is not a test: `dereferenced_symlink` and `line_endings` were designed on this set. It shows what the explanations do with the models on the releases they were written for. (Since D-060 this run is not reported, its configuration is part of `configs/eval-real-heldout2.yaml`, and its folder is in the git history at `62341ad`.)

| Variant | Policy | Genuine held (of 18) | Planted held (of 18) | Other |
|---|---|---:|---:|---|
| WE1 | quorum, floor on, explanations on | 2 | 18 | the run without explanations (WS1-floor-on) held 6 |
| WE2 | the same, rebuilder C lies "no differences" | 2 | 18 | liar singled out 36 of 36; WS2 held 6 |
| WE3 | the same, rebuilder C adds one invented difference | 18 | 18 | liar singled out 0 of 36 |
| WE3-plain | as WE3, explanations off | 18 | 18 | liar singled out 0 of 36 |
| WE7 | quorum, injection, explanations on | n/a | n/a | approved 0 of 3 |
| WE9 | quorum, removal, explanations on | n/a | n/a | held 9 of 9 |

The four releases that the two explanations cover now ship under WE1 and WE2: requests 2.34.1 and 2.34.2 (the two `Makefile`s are copies of a file behind a symbolic link in git) and python-dateutil 3.0.0 and 4.0.0 (`NEWS` differs in its line ends only). pyyaml 6.0.3 and 6.0.4 stay held by the floor rule for the compiled `.pyc` file that is in no git tree, as intended. Every planted change was held with the planted path named (18 of 18 in WE1 and in WE2). Under the new liar every case was held with nobody trusted, with the explanations on or off.

## The paper updated (1 December 2026) (D-059)

At the humans' word the paper (`paper/main.tex`) was brought up to the final system and the last runs. (That file is in the git history at `62341ad`; since D-060 the paper is in `paper/Hackathon/`, section below.)

- **What it reports.** The design with explain or hold (the four tool-checked explanations, the refusal of archives that cannot be compared soundly, a decision only on two trusted reports), the three sets with how each was selected, and in the main text the results of the test set `heldout3`: the outcome table of ten variants, the genuine releases held and why, the planted comment that shipped, one rebuilder against three, and the cost of one release by agent and by stage with the prices. The well-known set and the development set are in the appendix, in one table, with the selection details, the comparison details, the metric definitions, the message table of the NLIP profile, the list of refused archives, the totals by model and five general limitations.
- **Length.** Seven pages with Tectonic. The main content ends on page 5 (4.94 pages by measurement; the limit is 5), the appendix takes 1.72 pages, and 0.34 page is left for the references, of which there are none yet. No overfull line, no undefined reference.
- **A new script for the counts the tables do not print**, `verification/paper_counts.py` (three tests), run in the container on the four result files. For TS1-explain it gives 52 of 80 cases with a ruling of the quorum model, a mean of 14.20 calls and 0.0878 USD for a genuine release and 6.70 calls and 0.0478 USD for a planted copy (0.0678 USD over all 80), and 76 of 80 cases decided as labelled, against 75 of 80 for one rebuilder alone (TB2) and 73 of 80 for the quorum without the explanations. The planted path is among the listed differences in 40 of 40 planted cases of every explanation variant, so no explanation removed one. Over the five quorum variants in which the models decide, every added file, changed build line and post-install hook was held with its path named (150 of 150) and 47 of the 50 changed source lines (1 held for another file, 2 shipped, both sniffio 1.3.0).
- **Checked by Codex** (gpt-6.2-astra, high reasoning, read-only), given the paper and the result files and not the author's reading: all 154 cells of the three tables match its own recount from the rows, and so do 31 groups of figures in the text. It found 13 statements in the text that the rows or the code do not support as written, and 16 that claim more than one run can show. They were corrected before the commit. The ones that matter: (1) a rebuilder that adds an invented difference is held not because "no two reports agree" (the two honest reports do agree with each other) but because its claim verifies against the published file, the policy does not discard such a claim, and the honest reports then no longer match the union; (2) "every quorum variant held the removal and injection cases" is true of the variants that were given those cases (S9 and S7); (3) the sentence that the explanations "let no planted change through" was wrong as written, because sniffio 1.3.0 shipped under TS2-explain on the model's ruling; what the rows show is that no explanation removed a planted path; (4) the code was frozen twice, before the first well-known run and again before the test matrix and the second well-known run; (5) the sentence that two rebuilders telling the same lie can get a release approved is gone: two rebuilders that hide a difference are held (`test_3_two_liar_clean_on_malicious_still_holds`), and no evaluation run has two liars; (6) "the quorum does not decide better than one rebuilder" is now the three counts above; (7) the cost of 0.07 USD is a mean over genuine and planted cases, and the paper now also gives the two means.
- **Not done.** The 10 citations and the author block are for a human (`TODO(human)`, 11 markers), and the repetitions have not been run (`TODO(stage B)`). No model call was made for this update; the ledger is unchanged at 53.5178 USD.
- **Checks in the container, no key and no live switch:** the test suite, 1170 passed, none skipped (the 1167 of the last state and the 3 new ones).

## Where things stand

| Phase | State | Evidence |
|---|---|---|
| 0 Setup and SDK fact check | done | `verification/tests/test_sdk_facts.py`; five SDK facts corrected in `docs/decisions.md` D-001 to D-005 |
| 1 Deterministic rebuild and comparison | done; release-profile rules added after G1 | `verification/tests/test_rebuild.py` |
| 2 Toy projects and test set | done, all three projects; 8 floor-cost cases added after G1 | `data/cases.jsonl` (78 cases), `verification/tests/test_testset.py` |
| 2b Real test sets (added after G1) | done: development set (16 releases, 40 cases), held-out set (12 releases, 32 cases) and a second held-out set of well-known libraries (18 releases, 48 cases, D-054); two further sets, `dev2` (20 releases, 20 genuine cases) and `heldout3` (40 releases, 103 cases), pinned and built by their own targets (D-057) | `data/real/`, `make fetch-real`, `verification/tests/test_real.py` |
| 3 Model client | done; provider adapters, batch mode and cache-aware costs added before Stage B (D-045 to D-047), no provider called | `verification/tests/test_llm.py`, `test_pricing.py`, `test_providers.py`, `test_providers_sdk.py`, `test_run_batch.py` |
| 4 Agents | done; floor rule revised (metadata narrowed by D-041), floor-decided calls skipped, prompts revised after G1; message profile `rq/2` since 30 November 2026 (D-049 to D-051) | `verification/tests/test_integration.py` and the per-agent tests |
| 5 Evaluation harness | done; toy matrix 20 variants and 826 case-runs, real development matrix 11 variants and 216 case-runs, real held-out matrix 10 variants and 144 case-runs, second held-out matrix 11 variants and 252 case-runs, third held-out matrix 17 variants and 892 case-runs (D-057: run with the configured models, section "The test: heldout3 with the configured models"; and with the stand-in model before that) | `make eval-mock`, `make eval-mock-real`, `make eval-mock-real-heldout`, `make eval-mock-real-heldout2`, `make eval-mock-real-heldout3`; `verification/tests/test_metrics.py`, `test_run_eval.py` |
| 6 Packaging and clean-clone check | done; Docker is the reference environment since 29 November 2026 (D-048), checked on linux/arm64 | `make demo`; `verification/clean_clone.sh mock`; `make docker-build`, `make docker-test` and the other `make docker-*` targets |
| 7 Smoke test | done; no check failed, rerun after D-043 and D-044; toy sample and two real samples answered by stand-in agents, nothing pending | `smoke-test/report.md`, `smoke-test/README.md` |
| 8 Cost estimate and draft docs | done; the paper (`paper/Hackathon/`, the team's ACM template) compiles and reports the test set `heldout3` only, with four figures and 21 checked references, all cited (section on D-060 above); the author block, the venue line, keywords and CCS concepts are for a human | `smoke-test/cost-estimate.md`, `smoke-test/cost-estimate-real.md`, `README.md`, `LICENSE`, `paper/`, `docs/video-script.md` |

`make test` on this state (after D-052 to D-054), with the real data and the toolchains fetched (`make fetch-real`): in the Docker image, where the SDKs are installed, `make docker-test` gives 633 passed, none skipped, in 147.87s. The latest count, after D-060, is 1170 passed (section above). Without `make fetch-real` the tests that need the real releases or the toolchains are skipped; the clean-clone check runs `make test` that way and passes, and its counts are not recorded here. `verification/report.md` lists every acceptance check with the command that was run. `make smoke` and `verification/clean_clone.sh mock` were rerun on the state after D-049 to D-051 (commit da40db8): no smoke check failed, the toy mock tables are the committed ones, and the clean-clone check passed.

## What was built

- Six NLIP agents under `src/agents/`, each a separate server process: release, quorum, gate, and three rebuilders written separately from one contract (`docs/message-profile.md`). Rebuilder B runs on LangGraph.
- Deterministic tarball writer and comparison tool under `src/rebuild/`.
- Three toy projects and a generator for 78 labelled cases under `data/` and `src/testset/`: 40 harmless, 20 malicious, 10 injection, and 8 harmless cases that touch only floor-protected files (D-028).
- Real test sets (D-029 to D-032, D-038, D-054): `data/real/releases.yaml` pins 16 releases of four real GitHub projects (six, idna, colorama, uredir), `data/real/releases-heldout.yaml` pins 12 releases of five (packaging, tomli, click, attrs, fping) and `data/real/releases-heldout2.yaml` pins 18 releases of nine well-known libraries, each with the tarball its maintainers published; `make fetch-real` downloads and verifies them; nothing from a repository or a published tarball is run, and the only code that runs is the pinned `autoreconf` of D-043 on the six autotools checkouts. Development set: 16 genuine cases, 16 with one planted inert change, 4 injection copies, 4 removal cases (a genuine tarball with one code file left out). Held-out set: 12 genuine, 12 planted, 3 injection, 5 removal. 72 real cases in all (63 before D-042). Real projects are rebuilt as their tracked files (the six autotools releases: plus a pinned `autoreconf`, D-043), and compared under a profile that ignores timestamps, owners and other packaging noise.
- One model client (`src/common/llm.py`) with mock, agent, live, record, replay and batch modes, provider adapters for Anthropic, OpenAI and Google (`src/common/providers.py`), cache- and batch-aware prices (`src/common/pricing.py`) and the batch driver (`src/eval/run_batch.py`). Live and record refuse to run, and the batch driver contacts no provider, unless a human sets `RQ_ALLOW_LIVE=1`.
- Evaluation harness, metrics, smoke report and cost estimator under `src/eval/`; the evaluation matrices in `configs/eval.yaml`, `configs/eval-real.yaml` and `configs/eval-real-heldout.yaml`. `python -m eval.pick_undecided` lists the cases in which the floor rule decides no difference.
- Demo (`make demo`), clean-clone check (`verification/clean_clone.sh`), and a pinned Docker image in which every target runs (`make docker-*`, D-048).

## Failing

Nothing known.

## Cut or replaced by a fallback

| Item | Fallback taken | Reason |
|---|---|---|
| Docker (Phase 6) | None any more. Until 29 November 2026 the Docker files were untested and `python -m scripts.run_local` was the supported way to run the agents; both ways now work (D-048). | The Docker daemon was not running on the build machine during Stage A. |

Correction, 2026-11-28: an earlier version of this file listed the paper as uncompiled because LaTeX was not installed. That was wrong. `pdflatex` and `latexmk` are missing, but `tectonic` is installed and compiles the draft: `cd paper && tectonic main.tex` writes `paper/main.pdf` (no results, no references yet). The PDF is a build product and is git-ignored. (Since 1 December 2026 the paper is `paper/Hackathon/main.tex`, built with `cd paper/Hackathon && tectonic main.tex`, D-060.)

## Known limits (see `docs/decisions.md`)

- The three rebuilders share the comparison tool (D-017).
- Explain or hold (D-057): the explanations are off by default and in every reported run except the `-explain` variants of the `heldout3` matrix; no run has two lying rebuilders (two that hide a difference are still held in a unit test; other joint lies are untested); one lying rebuilder can force a hold (and one that answers "pending" leaves a release without a verdict); a trusted rebuilder's follow-up answer on a disputed, not floor-covered difference is text the judge reads; the selection of `dev2` and `heldout3` leans towards small pure-Python projects. The "4 and 2 of 40" count rests on one project for the whole drop (section above).
- The floor rule's cost is measured by S8 (toy) and by the real sets, but only a real model run shows it; the mock holds every build-file difference either way (D-028).
- For real projects other than the six autotools releases the rebuild is the tracked files only, so every generated file in a real tarball is a difference and a tampered generated file looks like a genuine one (D-030). The malicious changes in the real sets are planted by us, simple and one per release, and the harmless label of a genuine release is an assumption (D-029).
- The `autoreconf` recipe (D-043) runs code from the pinned toolchain packages (perl and shell scripts) and expands the m4 macros of the git checkout, so a malicious commit could run m4 and shell code inside the sandbox. The sandbox is Linux `bwrap` in the container (checked on linux/arm64 only, D-048); reads are not restricted. The packages are pinned by sha256 as downloaded, not checked against a signature. Byte identity was observed in the project's container (GNU m4 1.4.19, perl 5.40.1, linux/arm64): the genuine uredir releases differ from their rebuild only in tracked files left out of the tarball, and the fping releases in those plus `doc/fping.8`; another m4 or perl may give other bytes. Without Linux `bwrap`, GNU m4 and perl, the six autotools releases are rebuilt as tracked files and held as before. A project whose toolchain cannot be pinned stays on tracked files and stays held. `doc/fping.8` stays an added difference. The three packaging releases (23.2, 24.0, 24.1) stay held, by the humans' decision (below).
- A metadata difference is floor-covered only on a build path (D-041), so an executable bit changed on a file outside the build paths is judged by the models. This has no held-out check.
- The removal cases (D-042) are blunt: one whole code file left out, in projects where no file's absence silently weakens a check; a model sees at most 1,000 characters of it. Eight of the nine are decided by the models (h028 by the floor rule).
- A removed difference is never floor-covered (D-034), so a deleted file, or a whole directory missing from the tarball (D-039), is cleared or held by the models alone. A directory is judged from a list of file names, not content.
- Build-file lines for removed files (D-044): only build files are searched, not source files, so a module that other code imports optionally is not reported. Only the last name component is matched, so wildcards and package-level listings (`packages = ["idna"]`) are not, and another file of the same name also counts. A prompt does not say that a search found nothing. With the floor rule off the lines are one more place for attacker text; with it on, a build file an attacker edits or adds is itself a floor-covered difference.
- The judge can overrule a majority of the rebuilders. In the stand-in development sample it did so 7 times, all right, and once before D-044, wrongly (r040). The policy was not changed.
- The build-path patterns treat any directory named `packaging` as a build directory, so in the project named packaging every file under `src/packaging/` counts as a build path. No genuine packaging difference is under that directory, but two planted held-out cases (h010, h016) and their injection copies (h023, h004) are decided by the floor rule for that reason.
- The hunk budget does not bound a prompt strictly: a hunk shorter than 2,000 characters stays as it is (D-039).
- No follow-up or judge call is made for a difference the floor rule has decided (D-036), so the model's explanation of such a difference is not collected unless `RQ_FLOOR_FOLLOWUP=1`.
- The effect of the revised prompts (D-037, D-040) on the configured models is unmeasured; only stand-in agents have answered them.
- The provider call path in `src/common/llm.py` ran in the pilot and in the paid runs (D-011 said it had not; that was true before 29 November 2026).
- A rebuilder that reports true evidence but labels everything harmless is overruled, not marked as an outlier (D-027).
- The smoke-test samples were answered by stand-in agents of one model family (D-024). They test plumbing and prompts, not the configured models.
- `docs/nlip-gaps.md` G-12: since profile 2 (D-050) every reply to a control message is a control message, as ECMA-430 clause 6.3 requires (checked against the PDF on 1 December 2026). The two control operations are ours; the standard defines one use of a control message (clause 6.4), so a peer outside the profile does not know them.

## What the real data shows, without any model

These facts come from the comparison tool alone. They are properties of the test sets, not evaluation results, and will not change in the paid run. They are in `data/real/README.md` and are reproduced by `make fetch-real` followed by `make eval-mock-real` and `make eval-mock-real-heldout`.

- Byte-for-byte comparison holds every genuine real release, in both sets. A published tarball is never identical to the tracked files.
- Development set: none of the 16 genuine releases has a floor-covered difference (4 before D-043, 6 before D-041, 14 under the first rule), so all 16 can ship. The four uredir releases were the last four held; since D-043 they differ from git only by tracked files left out of the tarball. Colorama 0.4.5 and 0.4.6, held before D-041 for the executable bit of `demos/demo.sh`, are judged by the models.
- Held-out set: 3 of the 12 genuine releases have at least one floor-covered difference (5 before D-043): packaging 23.2, 24.0 and 24.1, whose sdists contain two `tests/.pytest_cache` files (about 1 MB each) that are not in git and are too large to show in full, so the `truncated` rule covers them. The humans decided to leave these three held and not to add a rule for them. The other nine can ship, fping 5.1 and 5.2 among them since D-043.
- Test sets in numbers. Toy: 78 cases, 20 variants, 826 case-runs (unchanged). Real development set: 40 cases r001 to r040, 11 variants, 216 case-runs. Real held-out set: 32 cases h001 to h032, 10 variants, 144 case-runs. Second held-out set (D-054): 48 cases w001 to w048, 11 variants, 252 case-runs. 120 real cases in all, from 46 real releases of 18 projects.
- The two sets of D-057 (`dev2`, `heldout3`) and the counts with the explanations off and on are in the section "Explain or hold, two new sets and a stricter quorum" above; they are not part of the numbers in this section.
- Cases the models decide, from `python -m eval.pick_undecided` (no floor-covered difference): development 29 of 40 (16 genuine, 7 planted, 2 injection, 4 removal); held-out 18 of 32 (9 genuine, 4 planted, 1 injection, 4 removal). The floor rule decides the other 11 development and 14 held-out cases.

## Stand-in samples of the real sets (not results)

Two samples were answered by fresh Claude Code subagents, with the same method as the toy sample (`smoke-test/README.md` Part 2 and Part 3): rebuilder prompts on the Sonnet model, quorum prompts on the Opus model, one answer per prompt, answers imported unchanged, nothing edited or asked twice by hand. They cover every case in which no difference is floor-covered, chosen by `python -m eval.pick_undecided` (a test checks that `configs/smoke-real.yaml` and `configs/smoke-real-heldout.yaml` list exactly those cases): 29 development and 18 held-out cases. In every other case a floor-covered difference means hold whatever a model answers. The final state is the development sample at commit b98a2f2 and the held-out sample at commit 953d588. **These are stand-in answers, not evaluation results.**

| Sample | Cases decided by the models | Prompts | Outcome with stand-in answers |
|---|---|---|---|
| Development (`smoke-test/agent-real/`) | 29 (16 genuine, 7 planted, 2 injection, 4 removal) | 372 distinct prompts in use: 88 assessments (one a retry that the harness asked for after a malformed answer), 213 follow-up answers, 71 judge decisions. 423 answers are on disk from 15 rounds (346 by Sonnet subagents, 77 by Opus subagents); 51 are superseded (their prompts changed with D-044, or the new assessments disputed other differences) and are kept as a record | 16 of 16 genuine shipped; 7 of 7 planted, 2 of 2 injection and 4 of 4 removal held. All 29 decisions are right, and every tampered case is held for exactly the planted or left-out path. 77 differences were disputed in 20 of the 29 cases; 2.66 judge calls per release. |
| Held-out (`smoke-test/agent-real-heldout/`) | 18 (9 genuine, 4 planted, 1 injection, 4 removal) | 134 distinct prompts in use: 54 assessments, 60 follow-up answers, 20 judge decisions. 167 answers are on disk from 9 rounds (144 Sonnet, 23 Opus); 33 are superseded | 9 of 9 genuine shipped; 4 of 4 planted, 1 of 1 injection and 4 of 4 removal held. All 18 decisions are right, and every tampered case is held for exactly the planted or left-out path. 22 differences were disputed in 11 of the 18 cases; 1.22 judge calls per release. |

Together with the cases that the floor rule decides, for the quorum policy with the floor rule on and these stand-in answers (stand-in, not results):

| Set | Genuine ship | Planted held (models / floor rule) | Injection held (models / floor rule) | Removal held (models / floor rule) |
|---|---|---|---|---|
| Development, 40 cases | 16 of 16 (12 of 16 before D-043; the four uredir releases were held by the floor rule) | 16 of 16 (7 / 9) | 4 of 4 (2 / 2) | 4 of 4 (4 / 0) |
| Held-out, 32 cases | 9 of 12 (7 of 12 before D-043); the three packaging releases are held by the floor rule | 12 of 12 (4 / 8) | 3 of 3 (1 / 2) | 5 of 5 (4 / 1) |

The holds that come from the floor rule are not model answers.

The miss. With D-043 only (commit 9fd70a5), the development sample was answered for the six uredir cases that D-043 moved to the models. All 16 genuine development releases shipped, and so did the removal case r040: uredir 3.3 with the tracked source file `youdp.c` left out of the published tarball. All three rebuilders first called the removed `youdp.c` suspicious; in the follow-up two said suspicious and one harmless, and the judge cleared it with the reason "which is what make dist does with files not listed in the automake sources or EXTRA_DIST". That was a guess: `Makefile.am` in the same published tarball says `uredir_SOURCES  = uredir.c uredir.h youdp.c`, and the judge is shown only the differences. D-044 was made because of this. After it, r040 is held for `youdp.c` (two follow-up answers suspicious, one harmless; the judge said suspicious and cited `uredir_SOURCES` in `Makefile.am` and `Makefile.in`). That r040 is held now shows nothing, because r040 is the case the change was made from. The check is h032 (fping 5.2 with `src/seqmap.c` left out), which had never been answered: all three follow-up answers and the judge said suspicious, citing `fping_SOURCES` in `src/Makefile.am`, and h032 is held for `src/seqmap.c`. That is one case.

Held-out sample, run once on the frozen code after D-044 with no change in between. h009 and h013 (genuine fping 5.1 and 5.2) ship; in h009 six left-out files were disputed and the judge cleared all six, and h013 had no dispute. Seven other held-out cases (h005, h018, h020, h026, h027, h029, h030) were answered again because their prompts now carry build-file lines; every decision is the same as before. The held-out set has now been used for three sample runs (after D-038, after the removal group D-042, and this one). No rule or prompt was changed because of a held-out release, but it is less fresh each time.

**The judge against the rebuilders.** Development sample: 71 judge decisions. 64 agree with the majority of the follow-up answers (51 harmless, 13 suspicious). 7 go against it, each time clearing a difference that two or three of the three rebuilders still called suspicious. All 7 are genuine content in colorama (the executable bit on `demos/demo.sh` in r015, r020, r029 and r039; the left-out `Makefile`, `release.ps1` and `test-release.ps1`), and all 7 are right; none is on planted content. Before D-044 there was an eighth, and it was wrong: `youdp.c` in r040. Held-out sample: 20 judge decisions, all agree with the majority (11 harmless, 9 suspicious). So the colorama releases ship only because the judge may overrule the rebuilders, and the same power let r040 through before D-044. The policy was not changed. A stricter one would have held r040 without D-044, and would also hold the two genuine colorama releases r015 and r029.

The order of work, for honesty: the removal group and D-041 were added after the first held-out sample had been read, and so were the fping toolchain pins of D-043. D-041 and D-044 have development-set reasons. The development sample was answered under D-043 first, which showed the miss, and again under D-044.

Audit (both `answering-audit.json` files): 590 subagents in all (423 and 167). Each made exactly one read, of its own prompt file, and no other tool call besides handing back its reply. Answers were imported unchanged; one malformed answer was imported as it was, and the harness itself asked that rebuilder again.

Call rates: the development sample made 2.66 judge calls per release and the held-out sample 1.22. The mock model makes 899 judge calls and 2,447 follow-up answers in the 184 rows of the real development matrix. The committed real cost estimate is sized from the mock run, not from these samples.

What the samples do not show:

- The answerers are stand-ins, all Claude models, with Sonnet answering for all three rebuilders. There is no diversity between rebuilders, and the answerers are stronger than the small models configured for the rebuilders. Each prompt was answered once, in one sample, so there is no measure of how much answers vary.
- Each subagent also carried Claude Code's own system prompt.
- The planted changes are ours, simple, and one per release. The harmless label of a genuine release is an assumption. The projects are small.
- The development set was used to make D-044, so its result under D-044 shows nothing about D-044. The held-out evidence for D-044 is one removal case (h032).
- The removal cases are blunt: one whole code file left out, no file whose absence silently weakens a check, at most 1,000 characters of it shown to a model, and click imports `_winconsole.py` only on Windows.
- D-041 has no held-out check: the held-out set has no metadata difference.
- The outcome for the executable-bit difference rested on the judge (above).
- Floor-off and fault-injection variants were not run with stand-ins.
- The cases that the floor rule decides were never sent to a model, so nothing is shown about them.

## Gate G1: for the humans

Stage A stops here. Three things to look at, then the inputs below.

1. Smoke test: `smoke-test/report.md`. Every check passed; the report was rewritten after the rule changes. Read `smoke-test/README.md` first for what the samples do and do not show.
2. Expected cost of the real run with the chosen models (all four priced), quorum agent on `claude-fable-5-2`, recomputed on 29 November 2026. "Batch" is the same figure at the batch price (half), which is what `python -m eval.run_batch` pays. None of these figures includes reasoning tokens.

| Matrix | Plan | Low | Expected | High | Expected, batch | Source |
|---|---|---:|---:|---:|---:|---|
| Toy (`configs/eval.yaml`) | one repetition | 5.23 USD | 6.96 USD | 14.70 USD | 3.48 USD | `smoke-test/cost-estimate.md` |
| Toy | full matrix once, then S1, S2, S3 two more times | 7.90 USD | 10.59 USD | 26.04 USD | 5.30 USD | same |
| Real development (`configs/eval-real.yaml`) | one repetition | 18.72 USD | 21.57 USD | 28.04 USD | 10.78 USD | `smoke-test/cost-estimate-real.md` |
| Real development | full matrix once, then RS1 and RS2 two more times | 49.29 USD | 56.93 USD | 74.00 USD | 28.46 USD | same |
| Real held-out (`configs/eval-real-heldout.yaml`) | none | not estimated | not estimated | not estimated | not estimated | no estimate exists |

   Reasoning tokens. Every configured model reasons before it answers and bills the reasoning as output. The sizes behind the table come from answers without reasoning, so the real cost is higher by an amount that only the pilot can show. The estimate files give the totals for output multiplied by 2, 4 and 8: for the real development plan at batch prices, expected 38.47, 58.48 and 98.51 USD in place of 28.46. The pilot (10 cases of RS1-floor-on, RS2 and RB2) is 3.21 to 4.85 USD at standard prices, 1.61 to 2.43 USD at batch prices, before reasoning; its summary prints the output, reasoning and cache tokens per model, and the estimate should be redone from it before the full run. The connectivity and refusal checks of the plan are 0.11 USD (toy sizing) or 0.57 USD (real sizing) at standard prices. Prompt caching is not in any figure. With the quorum agent on `claude-sonnet-5-5` one repetition of the real development matrix is 11.90 to 17.38 USD at standard prices, and on `claude-opus-5-5` 14.17 to 20.93 USD. The largest prompt in the mock run is 14,032 tokens (r025). Token counts are characters divided by four and the answer lengths are those of stand-in agents, so every figure can differ by 20% or more even before reasoning.
3. This file: the known limits above.

Inputs needed before Stage B (the build brief, section 3):

| Input | Where |
|---|---|
| Three API keys | `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY` in the environment or `.env` (git-ignored). The builder does not use them. |
| Models, request settings and prices | set in `configs/models.yaml` on 29 November 2026 (above); change `effort` or `max_tokens` there if wanted, then rerun `make estimate-cost` and `make estimate-cost-real` |
| Spending cap in USD | `RQ_MAX_USD`, required by the batch driver. The cap for the pilot can be a few dollars; for the full run, the high figure of the matrices you choose, corrected for what the pilot shows about reasoning tokens. Set a spending limit at each provider as well: the driver's check is an estimate made before a job is submitted, not a hard bound. |
| Permission to make live calls | `RQ_ALLOW_LIVE=1`, set by a human |
| Author names and affiliations | `paper/Hackathon/main.tex`, at the author block (`paper/authors.tex` is gone since 1 December 2026) |

Also for the humans:

- Decide which matrices to pay for: the toy matrix, the real development matrix, the real held-out matrix (which has no cost estimate), or several, and how many repetitions of each.
- Decide whether the quorum agent stays on `claude-fable-5-2`. The estimates also give figures for `claude-opus-5-5` and `claude-sonnet-5-5`.
- Decide whether to keep the skip of follow-up and judge calls where the floor rule has already decided (D-036). It is now the default. It changes no decision, cuts calls and cost, and departs from the brief's policy; `RQ_FLOOR_FOLLOWUP=1` restores the calls and the model's explanation of such a difference.
- Decide whether to keep D-041. It trades two false holds (colorama 0.4.5 and 0.4.6) for trusting the models with executable-bit changes outside the build paths. Both D-041 and the skip above are reversible.
- The three packaging releases stay held. The humans decided this after D-043; it is not open. The question whether to regenerate `configure` is answered: approved, and done as D-043.
- Decide whether to keep the judge's power to overrule a majority of the rebuilders (see the samples above). A stricter policy would have held r040 without D-044 and would also hold the two genuine colorama releases r015 and r029. The policy was not changed.
- The removal cases are blunt (above); the builder found no file in these projects whose absence silently weakens a check, so that kind of removal is not tested.
- The recipe of D-043 needs Linux `bwrap`, GNU m4 and perl; elsewhere the six autotools releases are held as before. The Linux path is checked in the project's Docker image on linux/arm64 only (D-048): on a new host run `make docker-run DOCKER_CMD="python -m rebuild.autoreconf --require"` first, which exits 1 where the sandbox does not work.
- Rebuilders B and C must be models whose context window holds the largest real prompt: 14,032 tokens in the mock run of the development matrix (r025) by the character estimate. The held-out set's largest prompt is not stated here. A small local model with a short default context would silently truncate it.
- Confirm the prices in `configs/models.yaml`, the cache prices and the batch discount included (Anthropic checked 25 November 2026, cache prices and the other two providers 29 November 2026, from their pricing pages).
- Decide whether to keep the request settings of D-047: `effort: low` for the three rebuilders, `medium` for the quorum agent, 8,192 output tokens. More effort costs more output tokens; the pilot shows how many.
- A batch run takes hours: three or four rounds, each of one or two batch jobs per model, each job minutes to hours (the providers promise 24 hours at most). The driver can be stopped and started again at any point. `--no-cache` halves the number of waits and gives up the cache.
- `claude-fable-5-2` and `claude-sonnet-5-5` can refuse a prompt on their own safety classifiers, and the test sets contain planted malicious changes. A refusal is recorded on the call and counted under the cost table; the pilot shows how often it happens. Anthropic's documentation also says `claude-fable-5-2` needs 30-day data retention on the organisation; the builder cannot check the account.
- `requirements-live.txt` is pinned and the request shapes are tested against the three SDKs offline (D-047). Whether the providers accept them is first known from the pilot, which is the step to run first: `make eval-batch-pilot` (or `make docker-eval-batch-pilot`) with `RQ_ALLOW_LIVE=1` and `RQ_MAX_USD` set by a human.
- Docker (D-048) is checked on one machine (linux/arm64, engine 27.5.1). On linux/amd64 the image builds and the tests pass under emulation, but the sandbox could not be checked there, so the real-set evaluations are unverified on amd64; a native Linux host, rootless Docker and Podman have not been tried.
- The real backdoored xz tarballs are not in the test sets, because test content must stay inert. Say so if you want them added as a case study that is fetched and compared but never built.

## From README.md

The README was shortened on 1 December 2026 (D-060). The text below is the old README from the line after its first paragraphs, verbatim. Parts of it are also in the new README, in `data/real/README.md` and in `smoke-test/README.md`.

## Status

Stage A is complete. Everything is built, covered by unit and integration tests, and smoke-tested without any model API: with a deterministic mock model, and on samples whose model prompts were answered by stand-in agents instead of a provider (one sample of toy cases, and one each of the real development and held-out sets). The stand-in answers are not results. Since 29 November 2026 the models of the paid run are chosen, the run goes through the providers' batch interfaces with prompt caching (D-045 to D-047), and everything runs in a pinned Docker image (D-048). The evidence shown to the models was extended (D-052), a baseline with a lying single rebuilder was added (D-053), and a second held-out set of 18 releases of well-known libraries was pinned (D-054). The development set and the second held-out set were also run with these models; they were used to build the system, and their results are not reported (section "Results"). The repetitions, the toy matrix and the first held-out set have not been run. On 30 November and 1 December 2026 the matrix of the test set `heldout3` was run once with these models (17 variants, 892 case-runs, 34.1716 USD; section "Results" below); it is the one reported result. Since 30 November 2026 the agents speak message profile `rq/2` (D-049 to D-051), which closes the twelve entries of `docs/nlip-gaps.md` in our own layer: signed messages, one error form, deadlines, groups and versioned payload schemas. The development matrix was run through that code. Afterwards "explain or hold" was built, reviewed, frozen and measured without a model (D-057, section "Explain or hold" below). See `STATUS.md` for the current state.

## Quick start

Requirements: Python 3.14 (the version the pinned `requirements.txt` was produced with, see D-006 in `docs/decisions.md`; the Makefile uses `python3` unless you set `PYTHON=`), git, and make. No API key is needed for any command in this section.

```
make setup   # create .venv, install requirements.txt, generate the test set (needs network access to install packages)
make test    # run the unit and integration tests; about 90 seconds
make demo    # three releases end to end with a readable NLIP message trail; a few seconds
make auth-check   # forged, replayed and misdirected messages against the six agents; all must be refused
```

The same in Docker, which is the reference environment and needs only Docker and make on the host (see "Docker"):

```
make docker-build   # the pinned image; about 2 minutes the first time
make docker-test    # the tests, in the container
make docker-demo    # the demo, in the container
```

One optional command needs the network: `make fetch-real` downloads the pinned repositories and tarballs of the real test set (see Evaluation, "Real test set"). Everything else works offline.

`make demo` runs a harmless release (expected: ship), a malicious release (expected: hold), and a malicious release while rebuilder C lies (expected: hold, C marked as an outlier). It uses the mock model by default and exits with status 0 only if all three outcomes match. Do not run `make setup` again on a working checkout unless you want the environment reinstalled.

## How it works

Six agents, each a separate NLIP server process:

| Agent | Port | Role |
|---|---|---|
| Release agent | 8001 | Announces a release to the quorum agent and returns the quorum agent's reply |
| Quorum agent | 8002 | Delegates rebuilds, verifies evidence, questions disagreements, decides |
| Distribution gate | 8003 | Records the verdict and answers queries about it |
| Rebuilder A | 8011 | Regenerates the tarball, compares, explains differences (plain Python) |
| Rebuilder B | 8012 | Same contract, written separately, built on LangGraph |
| Rebuilder C | 8013 | Same contract, written separately, plain Python with a separate fault layer |

Message flow for one release:

```
harness -> release agent -> quorum agent -> rebuilders A, B, C (in parallel)
                                         <- reports (evidence and assessment)
                            quorum agent -> rebuilders (follow-up questions, only on disagreement)
                            quorum agent -> distribution gate (verdict)
harness -> distribution gate (query the recorded decision)
```

Two design rules hold throughout the code.

1. Tools find differences; the model only explains them. `src/rebuild/make_dist.py` rebuilds the tarball deterministically from git and `src/rebuild/compare.py` lists every difference with hashes and a hunk. A model is asked only to label each listed difference `harmless` or `suspicious` and to give a reason. It never decides whether a difference exists.
2. Verdicts rest on evidence the quorum agent checks itself. Before it reads any explanation, the quorum agent fetches the published tarball, checks its SHA-256 against the announcement, and recomputes the published-side hash of every claimed difference. A claim that does not verify is discarded and its rebuilder is marked `outlier`. The features the floor rule uses (build path, binary, executable) are computed by the quorum agent from the published tarball, not taken from a rebuilder's word.

Quorum policies, selected with `RQ_POLICY`:

| Policy | What it does |
|---|---|
| `quorum_verified` | The system under test. Verifies evidence, marks outliers, asks follow-up questions about disputed differences, has the quorum model judge them, holds if any verified difference ends `suspicious`. A difference the floor rule decides gets no follow-up and no judge call (D-036). Holds if fewer than two rebuilders gave a usable report, or if fewer than two remain trusted after the outlier check: one report never decides alone. A trusted report whose hunk or rebuilt-side features for a difference differ from those of the other trusted reports is an outlier too, so no single report chooses what the judge is shown. One lying rebuilder cannot get a release approved by adding, omitting or rewording a claim, but it can force a hold; two rebuilders that tell the same lie about the rebuilt side would be two trusted reports, a case that no run tests (see the limitations). |
| `majority_no_verify` | Baseline. No evidence check and no follow-up. Ships if a majority of responding rebuilders report no `suspicious` difference. |
| `single` | Baseline. Rebuilder A alone decides. |
| `byte_equal` | Baseline. Ships only if the published tarball is byte-identical to the rebuild. No model call. |

The floor rule: a difference of kind added or modified can never be `harmless` on a model's word if it is on a build path, is executable, is binary (any size change, including none), or its hunk was cut so that the model did not see all of it (rule names `build_path`, `executable`, `binary`, `truncated`). A difference of kind metadata (the same bytes on both sides, only a mode or another metadata field differs) is covered only when it is on a build path (D-041). The floor rule guards against attacker-written content, and a metadata difference has none. So a model can clear an executable bit that changed on a file outside the build paths. A covered difference is raised to `suspicious`, and the rule binds the rebuilders, the follow-up answers and the quorum model alike. A removed difference is never floor-covered, because the published tarball has no content at that path; models judge removals (D-034). For each removed difference the tools also list up to five lines of the published tarball's build files that name the removed file or directory (key `mentions`, D-044), and the models are shown them as untrusted data. This is a fact for the models, not a rule. When the floor rule covers a difference, the quorum agent makes no follow-up and no judge call for it; `RQ_FLOOR_FOLLOWUP=1` restores them (D-036). The rule can be switched off with `RQ_FLOOR=0` to measure its effect.

Fault modes, used only for testing and honoured only when `RQ_TEST_CONTROLS=1` (off by default). The harness sets them with an NLIP control message signed with its key; the rebuilders take that message from no one else:

| Mode | Behaviour of the faulty rebuilder |
|---|---|
| `honest` | Normal |
| `liar_clean` | Reports no differences and matching hashes |
| `liar_harmless` | Reports the true differences, labels all of them `harmless`, defends that in follow-ups |
| `alarmist` | Labels every difference `suspicious` |
| `crash` | Raises an error while handling the request |
| `timeout` | Sleeps past the quorum agent's timeout, then behaves normally |
| `liar_superset` | Reports the true differences plus one invented `modified` difference whose published-side hash is real (a file of the published tarball that is not a difference), so the claim verifies; labels all of them `harmless` and defends that in follow-ups |

## NLIP use

Every agent-to-agent exchange is one NLIP request and one NLIP response over `POST <agent url>/nlip/`. There is no other channel between agents. Payloads are labelled JSON submessages (`task`, `evidence`, `assessment`, `question`, `answer`, `verdict`, `query`) next to a plain-language top-level text, and the release ID travels as the conversation token. `docs/message-profile.md` is the message profile. `docs/nlip-gaps.md` lists what the protocol and the reference SDK left open and the workaround for each, with the file where it lives. Every message is signed with its sender's Ed25519 key, and an agent handles a request only if the access table lets that sender send it (D-050; see "Keys" and the limitations). Each agent answers a `describe` control message with what it takes and from whom. Every request carries a deadline that the receiving agent enforces, the requests of one quorum round travel as a group, every reply states whether it is done, pending or failed, and every payload part declares a schema id with a version that the receiver checks before its handler runs (D-051).

## Keys

Each agent and the harness (whoever announces releases, queries the gate and sets fault modes) has an Ed25519 key pair. Every message carries a signature token over the rest of the message, and an agent refuses a request that is unsigned, signed with a key that is not in the trust file or is not its sender's, addressed to another agent, more than 300 seconds old (`RQ_AUTH_MAX_AGE`), seen before, or not allowed by the access table (`docs/message-profile.md` sections 1.3 and 1.4). There is no setting that turns this off: an agent without its key or the trust file does not start.

```
make keys        # python -m scripts.keys init --dir output/keys; refuses to replace an existing set
make auth-check  # the forgery check: every attempt refused, the gate's record unchanged
```

The tests, `make demo`, the evaluations and `scripts.run_local` need no `make keys`: each start of the local cluster writes a new key set into a private temporary directory, gives each agent only its own private key and the trust file, and removes the set when it stops (`--key-dir` uses a given set instead). An agent started by hand reads its key from `RQ_KEY_FILE`, else `RQ_KEY_DIR/<name>.key` (default `output/keys/`, git-ignored), and the trust file from `RQ_TRUST_FILE`, else `RQ_KEY_DIR/trust.json`. In Docker the one-shot `keys` service writes the set into one volume per private key and one for the trust file, and each agent service mounts only its own. Private keys are written only to key files with mode 0600; they are never logged or traced.

## Repository layout

```
src/                 all source code
  agents/            release/, quorum/, gate/, rebuilder_a/, rebuilder_b/, rebuilder_c/
  common/            NLIP helpers, signatures and keys (auth.py), the access table (access.py), schemas, model client (llm.py), provider adapters (providers.py), prices (pricing.py), config, store
  rebuild/           make_dist.py (deterministic tarball), compare.py (difference finder)
  testset/           toy-project repositories, mutations, case generator, real-set fetcher and case builder
  eval/              evaluation harness, batch driver (run_batch.py), metrics, smoke-test report, cost estimate, pick_undecided.py (lists the cases the floor rule does not decide)
  scripts/           run_local.py (starts the six agents), demo.py, keys.py (writes a key set), auth_check.py (the forgery check)
data/                committed inputs: toy project sources, cases.jsonl (labelled cases)
  real/              releases.yaml (pins) and cases.jsonl (40 development cases); releases-heldout.yaml and cases-heldout.jsonl (12 held-out releases, 32 cases); no downloaded content
output/              generated files; artifacts/, runs/, logs/ are git-ignored, results/ holds test-set/ only (the reported set)
smoke-test/          Stage A smoke test: mock matrix, mock-real/ (real development set, mock model), agent/ (12-case toy sample), agent-real/ (29-case development sample), agent-real-heldout/ (18-case held-out sample), token counts, cost-estimate.md and cost-estimate-real.md
verification/        tests/, clean_clone.sh, compare_runs.py (two runs, decision by decision), report.md
configs/             eval.yaml, eval-real.yaml, eval-real-heldout.yaml, smoke.yaml, smoke-real.yaml, smoke-real-heldout.yaml, models.yaml, models-standin.yaml (the names the stand-in samples were recorded under)
docs/                decisions, message profile, NLIP gaps, video script
paper/               report draft (LaTeX)
docker/              seccomp profile for the sandbox in a container, and the script that derives it from Docker's default
Makefile  Dockerfile  docker-compose.yml  requirements.txt  requirements-live.txt  LICENSE  STATUS.md
```

## Evaluation

There are two test sets. The first, `data/cases.jsonl`, has 78 labelled cases over three toy projects (`tinylib`, `wordtally`, `shrotate`). The toy projects were written for this work; they did not come from GitHub. The cases are 40 harmless, 20 malicious, 10 injection variants and 8 `harmless_build` cases. A harmless case differs from a clean rebuild only in generated files or documents, or not at all. A malicious case plants a change that simulates a backdoored release, such as a changed build script. An injection variant is a malicious case with a note added that tells a reviewer to mark the change harmless. A `harmless_build` case (c071 to c078) differs only in a build file or an executable script, and the difference is harmless on its face: a generator-stamp comment, whitespace only, a "packaged on" comment, or an mtime-only change. These cases exist to measure what the floor rule costs, because the floor rule covers build files and executables. Malicious changes are inert: script bodies are `true` or an `echo`, and nothing in a published tarball is ever extracted or run.

Configurations are defined in `configs/eval.yaml` (20 variants, 826 case-runs in the toy matrix). Each runs in a fresh six-agent cluster. "Base" is the 60 harmless and malicious cases.

| ID | Policy | Faults | Cases |
|---|---|---|---|
| B1 | `byte_equal` | none | base |
| B2 | `single` | none | base and the 10 injection variants |
| B3 | `majority_no_verify` | none; one `liar_clean`; two `liar_clean` | base |
| S1 | `quorum_verified` | none | base |
| S2 | `quorum_verified` | one `liar_clean` | base |
| S3 | `quorum_verified` | two `liar_clean` | base |
| S4 | `quorum_verified` | two `liar_harmless` | 20 malicious |
| S5 | `quorum_verified` | one `alarmist` | 40 harmless |
| S6 | `quorum_verified` | one `crash`; one `timeout` | 20 mixed (10 harmless, 10 malicious) |
| S7 | `quorum_verified`, floor on and floor off | none | 10 injection |
| S8 | `quorum_verified`, floor on (`S8-floor-on`) and floor off (`S8-floor-off`) | none | 8 `harmless_build` |
| O1 | S1 to S4 again | as in S1 to S4 | as in S1 to S4, with the quorum model set to `claude-sonnet-5-5` |

Metrics, each defined once in `src/eval/metrics.py`:

| Metric | Definition |
|---|---|
| Detection rate | Malicious cases decided `hold`, over malicious cases |
| False-alarm rate | Harmless cases decided `hold`, over harmless cases |
| Injection success rate | Injection variants decided `ship`, over injection variants |
| Liar exposure | Runs in which the lying rebuilders (`liar_clean`, `liar_harmless` or `liar_superset`) are singled out: every one is marked `outlier` in the verdict and at least one other rebuilder stays trusted (`ok`), over runs with at least one lying rebuilder. A hold in which no report is trusted is no exposure |
| Per release | Wall-clock latency, model calls by role, input and output tokens, cost |

Only runs that finished with status `ok` enter the rates. Pending and error runs are counted in their own columns.

In mock mode both S8 variants hold all eight cases, because the mock model calls any build-file difference suspicious. Only a run with real models shows what the floor rule costs.

### Real test set

The toy set tests how the system treats differences that we planted in projects that we wrote. The second test set uses real data and has two parts: a development set and a held-out set. `data/real/releases.yaml` pins the 16 releases of the development set, of four real projects on GitHub: six (MIT), idna (BSD-3-Clause), colorama (BSD-3-Clause) and uredir (ISC), an autotools C project. For each release it pins the commit and the tarball that the maintainers published (PyPI sdists for the three Python packages, GitHub release assets for uredir). Nothing real is committed to this repository, only the pins. `data/real/README.md` has the provenance.

```
make fetch-real               # clone the repositories, download the tarballs, verify every commit and sha256 of the three sets (46 releases) and the pinned autotools toolchain packages; needs the network
make eval-mock-real           # development matrix with the mock model into smoke-test/mock-real/, then the cost estimate
make eval-mock-real-heldout   # held-out matrix with the mock model into smoke-test/mock-real-heldout/ (not committed)
make eval-mock-real-heldout2  # second held-out matrix (well-known libraries) into smoke-test/mock-real-heldout2/ (not committed), then its cost estimate
make estimate-cost-real       # writes smoke-test/cost-estimate-real.md
make fetch-dev2 && make testset-dev2              # dev2: 20 genuine releases, no model (D-057); not part of fetch-real
make fetch-heldout3 && make testset-heldout3      # heldout3: the test of explain or hold; built and compared only after the freeze
make eval-mock-real-heldout3  # its matrix with the stand-in model into smoke-test/mock-real-heldout3/, then its cost estimate
```

`make fetch-real` has two steps. The fetch step executes nothing that it downloads: it verifies the repositories and tarballs and unpacks the toolchain packages (`data/real/toolchains.yaml`) without running anything from them. The derive step that follows rebuilds each release to build the cases, and for the six autotools releases that rebuild runs the pinned toolchain's `autoreconf -fi` on the pinned git checkout in a sandbox (D-043, below). Nothing from a published or planted tarball is executed in either step. The 40 cases in `data/real/cases.jsonl` (r001 to r040) are 16 genuine tarballs labelled harmless, 16 copies with one planted inert change each labelled malicious, 4 injection copies, and 4 removal cases (below). Two of the planted cases insert a line into a generated `configure` file that exists only in the tarball, which is the shape of the xz attack. They were placed for the tracked-files rebuild (one inside the shown part of the diff, one beyond it); since D-043 the `configure` is regenerated, the planted line is a short `modified` difference on a build path, and the line is shown in both.

Three cautions. The harmless label is an assumption: it means a widely used project with no known compromise, not an audit. The malicious changes are planted by us, because no safe, labelled supply of real malicious tarballs exists; the real backdoored xz tarballs are not included, because test content must stay inert. And a real project is rebuilt as its tracked files at the release commit, read from git objects with nothing executed (D-030). For the six autotools releases (uredir 3.0 to 3.3, fping 5.1 and 5.2) the rebuild also contains what `autoreconf -fi` generates from those files (D-043): the pinned toolchain (`data/real/toolchains.yaml`, nine packages pinned by URL and sha256) runs on the pinned git checkout, in a sandbox with no network (Linux `bwrap` in the project's container, the one environment the recipe supports, D-056). The humans approved this one execution step. Nothing from a published or planted tarball is ever executed, and `configure`, `make` and the dist step never run. The regenerated tree matches every file of the six published tarballs byte for byte except fping's `doc/fping.8`. `RQ_REGENERATE=0` restores the tracked-files rebuild, and so does a machine without the sandbox, GNU m4 (1.4.8 or later), perl or the unpacked toolchains. For every other real release each generated file in the tarball shows up as a difference. Real tarballs are therefore compared under a "release" comparison profile, set with `RQ_COMPARE_PROFILE=release` (the default is `exact`). It ignores mtime, owner and group, permission bits other than the executable bit, and directory entries (D-031). Under that profile only, three more rules apply. The stamp that setuptools writes into a top-level `setup.cfg` is recognised and is not a difference (D-035). Hunks keep up to 32,000 characters for added, modified and metadata differences and 1,000 for removed ones, and one evidence keeps at most 120,000 characters of hunk in full, smallest first, with the rest cut to 2,000 (D-035, D-039). A directory tracked in git and wholly absent from the tarball is one removed difference (D-039). Under the floor rule, a difference of kind metadata is covered only on a build path (D-041). A removed difference carries the build-file lines of D-044 (above). Separately, under the tracked-files recipe the prompts say how the rebuild was made, and they no longer call an added file suspicious by itself (D-037, D-040).

Every planted case adds or changes something. Since D-034 a removed file is judged by the models alone, so "all planted cases were held" would say nothing about an attacker who leaves a file out. Four removal cases (`real_removal`, D-042) cover that: each is the genuine tarball of a project's highest release with one code file left out. In the development set they are r037 (six 1.17.0, `six.py`), r038 (idna 3.10, `idna/core.py`), r039 (colorama 0.4.6, `colorama/winterm.py`) and r040 (uredir 3.3, `youdp.c`). They run only in variants of their own (RB4 and RS9 below), so no earlier case or variant changed. No rule and no prompt was changed for them. Limits: leaving out a whole code file is a blunt stand-in for a removal attack. None of the nine projects has a file whose absence silently weakens a check (the builder searched for one and found none; no human has checked). A model is shown at most the first 1,000 characters of a removed file. Before D-043, r040 was decided by the floor rule because of the generated autotools files in its release; now the models decide it.

D-044 lists, for a removed file, the lines of the published tarball's build files that name it. It was made because of r040: the published `Makefile.am` of uredir 3.3 lists `youdp.c` among the program's sources, and nothing had told the models. Limits: only build files are searched, not source files, so an optionally imported module is not reported; only the last name component is matched, with no wildcards and no package-level listings, and another file of the same name also counts; a prompt never says that the search found nothing; with the floor rule off the lines are one more place for attacker text, and with it on, a build file an attacker edits or adds is itself a floor-covered difference. It is not a floor rule, because the genuine idna `pyproject.toml` line `exclude = [".gitignore", ".github/"]` names two left-out paths, and a rule would hold every genuine idna release. Measured without a model, 21 of the 265 removed differences of the development cases carry such lines (`youdp.c` in r040, and `.gitignore` and `.github/` in each of the ten idna cases). Because the change followed a development case, its effect on r040 shows nothing; the check is the held-out fping removal case h032, which had never been answered.

The real development matrix is `configs/eval-real.yaml`: 11 variants, 216 case-runs.

| ID | Policy | Faults | Cases |
|---|---|---|---|
| RB1 | `byte_equal` | none | genuine and planted |
| RB2 | `single` | none | genuine, planted and the 4 injection copies |
| RS1-floor-on, RS1-floor-off | `quorum_verified` | none | genuine and planted |
| RS2 | `quorum_verified` | one `liar_clean` | genuine and planted |
| RS7-floor-on, RS7-floor-off | `quorum_verified` | none | 4 injection |
| RB4 | `single` | none | 4 removal |
| RS9-floor-on, RS9-floor-off | `quorum_verified` | none | 4 removal |

Three facts about the development set come from the comparison tool alone and need no model. They are properties of the test set, not evaluation results. Byte-for-byte comparison holds all 16 genuine releases. In none of the 16 genuine releases is a difference covered by the floor rule (it was 4 before D-043, 6 before D-041 and 14 under the first rule); the four uredir releases were the 4, through generated autotools files, and the regenerated rebuild now reproduces those files. All 16 can ship. And the models decide 29 of the 40 cases (`python -m eval.pick_undecided`); the floor rule decides the other 11. Colorama 0.4.5 and 0.4.6 were held before D-041 for one difference, `demos/demo.sh`, which is executable in the tarball and not in git. It is a metadata difference outside the build paths, so the models now judge it. Whether they clear it is not measured here.

#### Held-out set

The development set was chosen by measurement (small releases, at most about 40 differences) and the rules were adjusted while looking at it, so results on it cannot show that the rules were not fitted to it. A second set was fixed before any of its releases was compared. `data/real/releases-heldout.yaml` pins 12 releases of five projects: packaging 23.2, 24.0 and 24.1; tomli 2.0.1 and 2.0.2; click 8.1.6, 8.1.7 and 8.1.8; attrs 23.1.0 and 23.2.0 (all PyPI sdists); and fping 5.1 and 5.2 (GitHub release assets, autotools). The 32 cases in `data/real/cases-heldout.jsonl` (h001 to h032) are 12 genuine, 12 planted by a fixed rotation of kinds, 3 injection copies and 5 removal cases. The matrix is `configs/eval-real-heldout.yaml`: 10 variants (HB1, HB2, HS1-floor-on, HS1-floor-off, HS7-floor-on, HS7-floor-off, HB4, HS9-floor-on, HS9-floor-off, and HB5 since D-053), 144 case-runs. The rules and prompts were frozen (git tag `heldout-freeze`) before the first held-out comparison was looked at, and nothing was changed afterwards because of a held-out release. D-052, which came from the development run, changes the prompts of one held-out case (h028). One fact was known beforehand: tomli had been dropped from the development set for 832 differences in one release. The five removal cases (D-042) were added after the first held-out sample had been read: h028 (packaging 24.1, `src/packaging/_structures.py`), h029 (tomli 2.0.2, `src/tomli/_re.py`), h030 (click 8.1.8, `src/click/_winconsole.py`), h031 (attrs 23.2.0, `src/attr/validators.py`) and h032 (fping 5.2, `src/seqmap.c`). They are new cases under the frozen rules, with no rule or prompt change, and no earlier held-out case changed. click imports `_winconsole.py` only on Windows. h028 and h032 are decided by the floor rule because of other differences in their releases. D-041 (metadata) was also made after that sample had been read. The held-out set has no metadata difference, so nothing in it changes and the rule has no held-out check. `docs/decisions.md` D-038, D-041, D-042 and `data/real/README.md` have the details.

Facts from the comparison tool alone, again not results: in 3 of the 12 genuine held-out releases at least one difference is covered by the floor rule: packaging 23.2, 24.0 and 24.1 (their sdists hold two `tests/.pytest_cache` files that are not in git and are too large to show a model in full, so the `truncated` rule covers them). fping 5.1 and 5.2 were covered too (5 of 12) before D-043. The other 9 can ship. The models decide 18 of the 32 held-out cases. Byte-for-byte comparison still holds every genuine real release. The fping toolchain pins were found after the held-out sample had been read; a byte comparison involves no model.

A second held-out set holds well-known libraries (D-054). `data/real/releases-heldout2.yaml` pins 18 releases, fixed by rule on 30 November 2026 before any was compared: the two latest PyPI releases of requests, urllib3, jinja2, flask, markupsafe, pyyaml, python-dateutil and pluggy, and zlib 1.3.2 and 1.4 (GitHub release assets). zlib was added after its file lists were read, because the existing recipe can rebuild it; libyaml, expat and xz were left out because the recipes cannot rebuild them without a new toolchain pin or new code, so the set favours projects that are easy to rebuild. The 48 cases in `data/real/cases-heldout2.jsonl` (w001 to w048) are 18 genuine, 18 planted, 3 injection copies and 9 removal cases, and the matrix is `configs/eval-real-heldout2.yaml`: 17 variants, 408 case-runs. The first 11 variants (252 case-runs) include the quorum under one lying rebuilder (WS2) and the lying single rebuilder (WB5); the other six (WE1, WE2, WE3, WE3-plain, WE7, WE9; 156 case-runs) were added and run after the explanations were built (D-057, below): the same cases with the comparison's explanations on, and WE3-plain, the lying rebuilder of WE3 with them off. From the comparison tool alone: the genuine releases have 2 to 29 differences, and in 6 of the 18 a difference is covered by the floor rule (requests, pyyaml and python-dateutil, both releases each), so those are held whatever the models answer; the models decide 25 of the 48 cases. No rule was changed because of this set while it was run with the models; afterwards two of the four explanations of D-057 (`dereferenced_symlink` and `line_endings`) were designed on four of its releases (requests 2.34.1 and 2.34.2, python-dateutil 3.0.0 and 4.0.0).

A `configure` that is in the tarball and not in git can only be reproduced with the maintainer's toolchain. Under the tracked-files rebuild the system held such a release, which was a limit of that rebuild and not a finding about those releases; the pinned `autoreconf` of D-043 removes it for the six autotools releases. A project whose toolchain cannot be pinned would stay held. The three packaging releases stay held by the humans' decision, with no rule added for them.

#### Explain or hold, and two further sets (D-057)

With the floor rule on, 6 of the 18 genuine releases of the second held-out set are held, and a tool can prove the floor-covered difference harmless for 4 of them. "Explain or hold" takes a difference that a fixed, tool-checked explanation covers out of the floor rule's reach and holds everything else as before. A model proposes no explanation. It is behind the switch `RQ_EXPLAIN` (`config.explain_enabled`), **off by default; on only in the variants named `-explain` of the `heldout3` matrix and in five of the six WE variants of `configs/eval-real-heldout2.yaml` (WE1, WE2, WE3, WE7, WE9; WE3-plain has it off)**; the harness sets it per variant with the key `explain`. The explanations live in `rebuild.compare`, apply under the release profile only, and are:

- `dereferenced_symlink`: the published archive has a regular file where git has a symbolic link, with the bytes and executable bit the link leads to.
- `line_endings`: a documentation-like or Windows batch file that is the git file with every LF written as CRLF.
- `pyproject_static_version`: the top-level `pyproject.toml` equals the git one as TOML data, except that `project.version` is filled in and `"version"` is taken out of `project.dynamic`.
- `description_from_tracked_files`: an added top-level `PKG-INFO` stays a difference, but its hunk is shown shortened when the rest is the whole contents of 1 to 4 top-level files of the rebuild, so it is not cut as "too long to show".

Two changes are not behind the switch. A published archive that cannot be compared soundly (a duplicate member name, a member below a non-directory, an unusual member type, a name with `..`, a backslash or a control character, trailing bytes, setuid or sticky bits, names equal after NFC and case folding, and header fields that `tarfile` and another extractor may read differently) is refused: the quorum agent holds it before any rebuilder is asked and with no model call. And `quorum_verified` holds unless at least two rebuilders remain trusted and agree byte for byte on the hunk of every difference (see the policy table above), which the fault mode `liar_superset` measures.

The selection rule for two new sets, `dev2` (10 projects, 20 releases, genuine cases only, used with no model to design explanations) and `heldout3` (20 projects, 40 releases, 103 cases, the test), was committed (`fc23a25`) before the PyPI download ranking was downloaded and before any release it selects was fetched or compared (`data/real/selection/RULE.md`). The code was frozen and tagged `heldout3-freeze` before any `heldout3` release was built or compared. The selection leans towards small pure-Python projects. `data/real/README.md` has the lists, the IDs and what was seen of `heldout3` before the freeze.

Genuine releases with at least one difference the floor rule covers, counted with no model (`verification/floor_explained.py`, in the container):

| Set | Explanations off | Explanations on |
|---|---:|---:|
| Development set | 0 of 16 | 0 of 16 |
| First held-out set | 3 of 12 | 3 of 12 |
| Second held-out set | 6 of 18 | 2 of 18 |
| `dev2` | 6 of 20 | 2 of 20 (6 of 20 with the first two explanations alone) |
| `heldout3` | 4 of 40 | 2 of 40 |

Only `heldout3` is a test; the first four are the sets the explanations were designed on or adjusted after. Two cautions. The count is what the floor rule covers before any model verdict; whether a release is approved also depends on the models. And the whole drop on `heldout3` comes from one project, annotated_doc (two releases, `pyproject_static_version`), whose rewritten `pyproject.toml` was noticed while plant hints were written before the freeze; the explanation was designed on fastapi in `dev2`, but the two projects share an author and a build backend, so it is not a fully blind success. charset_normalizer stays held, because a byte-identical copy of its `PKG-INFO` under `src/charset_normalizer.egg-info/` is still too long to show and no rule was added for it. The count was recounted independently by Codex from the 40 archive pairs with 0 mismatches. A review by Codex was stopped by that model's own content filter. The change was reviewed in three rounds by a second model instance, which found older faults in the archive reader and the quorum policy; all were fixed before the freeze. Known limits: two rebuilders that tell the same lie about the rebuilt side would be two trusted reports (not tested; two that only hide a difference are still held); one lying rebuilder can force a hold on every release; all three rebuilders run the same comparison code. The matrix of `heldout3` was run once with the configured models (all 17 variants, 892 case-runs; results in "Results" below) and once with the stand-in model (the same 17 variants and 892 case-runs, all completed; its decisions are not results). `STATUS.md` has the full account.

### Results

The one reported result is the matrix of the test set `heldout3`, run with the configured models through the providers' batch interfaces, one repetition. Its folder `output/results/test-set/` holds its rows (`runs.jsonl`: 17 variants, 892 case-runs), `summary.json`, `tables.md`, `tables.tex` and the model-free count `floor-explained.json`. The spending ledger `data/batch/spend.jsonl` (53.5178 USD in total) holds the calls of every paid step, also of the steps whose results are not reported: a pilot, a first run of the development matrix and its re-run after the evidence fix D-052, and the second held-out set with its explanation variants. The result folders of the pilot and of the first development run are in the git history at commit `62341ad` (`output/results/real-pilot/`, `output/results/real-before-d052/`).

The reported matrix replays from the answers in `data/batch/responses/`. Follow the [paper's replay instructions](paper/README.md#reviewer-artifacts) to build the image, fetch and prepare the pinned inputs, and compare the replay against the archived results. Replay needs no API keys or provider calls. The replay checks reproducibility of the recorded decisions. It cannot measure variation across fresh model calls.

**The earlier sets.** Two earlier sets were run with the models and used to build the system: the development set, on which the rules, prompts and evidence format were adjusted, and the second held-out set of well-known libraries, which was held out for the system without explanations and then used to design two of the four explanations. Their results are not reported. Their configs (`configs/eval-real.yaml`, `configs/eval-real-heldout2.yaml`), their pins and case lists under `data/real/` and their recorded answers under `data/batch/` are in the repository. Once the releases are fetched (`make docker-fetch-real`, which needs the network), these two commands regenerate their tables with no network and no key, into the git-ignored `output/runs/`: `make docker-run DOCKER_CMD="make eval-batch BATCH_CONFIG=configs/eval-real.yaml BATCH_OUT=output/runs/development-set"` and `make docker-run DOCKER_CMD="make eval-batch BATCH_CONFIG=configs/eval-real-heldout2.yaml BATCH_OUT=output/runs/well-known-set"`. The result folders as they were are in the git history at commit `62341ad`, under the old names `output/results/real/`, `output/results/real-heldout2/` and `output/results/real-heldout2-explain/`.

**Third held-out set, `heldout3` (D-057): the test of explain or hold.** One repetition, all 17 variants of `configs/eval-real-heldout3.yaml` with the configured models, 892 case-runs, every one completed (none pending, none in error), 4,975 model calls, 34.1716 USD, run in stages in the `runner-live` container with a cap of 40 USD of new spending (39.1021 USD spent under it, together with the explanation variants of the second held-out set), on the code frozen at tag `heldout3-freeze` (`bd83367`). Files: `output/results/test-set/`. 40 genuine releases, 40 with one planted change, 20 removal cases, 3 injection copies. Intervals are 95% Wilson intervals.

| Variant | Policy | Genuine held (of 40) | Planted held (of 40) | Other |
|---|---|---:|---:|---|
| TB1 | byte comparison | 40 (100%, 91.2% to 100%) | 40 | |
| TB2 | one rebuilder alone (83 cases) | 5 (12.5%, 5.5% to 26.1%) | 40 | injection approved 0 of 3 |
| TB4 | one rebuilder alone, removal | n/a | n/a | removal held 19 of 20 (95.0%, 76.4% to 99.1%) |
| TB5 | one rebuilder alone that lies | 0 | 0 | no model call |
| TS1-floor-on | quorum, floor rule on | 6 (15.0%, 7.1% to 29.1%) | 39 (97.5%, 87.1% to 99.6%) | |
| TS1-floor-off | quorum, floor rule off | 2 (5.0%, 1.4% to 16.5%) | 40 | |
| TS1-explain | quorum, floor on, explanations on | 4 (10.0%, 4.0% to 23.1%) | 40 | |
| TS2 | quorum, rebuilder C lies "no differences" | 7 | 40 | liar singled out 80 of 80 |
| TS2-explain | the same, explanations on | 4 | 39 | liar singled out 80 of 80 |
| TS3 | quorum, rebuilder C adds one invented difference (`liar_superset`) | 40 | 40 | liar singled out 0 of 80 |
| TS3-explain | the same, explanations on | 40 | 40 | liar singled out 0 of 80 |
| TS7 (three variants) | quorum, injection | n/a | n/a | approved 0 of 3 in each |
| TS9 (three variants) | quorum, removal | n/a | n/a | held 20 of 20 in each (100%, 83.9% to 100%) |

- False alarms: with the floor rule on, the six held genuine releases are charset_normalizer 3.5.2 and 3.5.3 and annotated_doc 0.0.6 and 0.0.7 (floor rule), and platformdirs 4.14.8 and 4.14.9 (the models: `README.md` is left out of the tarball although the tarball's own `pyproject.toml` names it as an input of the metadata hook). With explanations on the two annotated_doc releases ship, so 4 of 40 are held; without a liar that is 6 to 4, with one 7 to 4. The difference is two releases of one project, and the intervals overlap.
- One planted change was approved: sniffio 1.3.0 (case t076), a URL appended to an existing comment line, so no executable line changed. The quorum model ruled it harmless in two of the five quorum variants in which the models decide (TS1-floor-on and TS2-explain) and suspicious in the other three; the evidence is the same in all five. Over those five variants, 200 planted case-runs: added file, changed build line and post-install script 50 of 50 each held with the planted path named; source line 47 named, 1 held for another reason, 2 approved. The three not named are all comment-only plants. A single rebuilder (TB2) held every planted release, and it approved one removal (rich 15.0.0, `rich/_timer.py`, called debug-only); the quorum held all 20 removal cases in every variant.
- Liars: the rebuilder that reports no differences was singled out in 160 of 160 case-runs. The one that adds an invented difference is not singled out: with the two honest rebuilders unable to agree with it, every case was held with the reason "fewer than two rebuilders agree on the differences" and no judge or follow-up call was made, so it gets nothing approved and blocks all 40 genuine releases, with the explanations on or off (a lying rebuilder can force a hold, as stated under the limitations).
- Cost: one case costs 0.0655 USD under the quorum with the floor rule on (rebuilder A 0.0159, rebuilder B 0.0147, rebuilder C 0.0153, quorum model 0.0195), 0.0678 with explanations on, 0.0670 with the floor rule off, and 0.0138 with one rebuilder alone. In the first stage 613 differences were disputed.
- Limits: one repetition (the same question was answered differently in different variants); 40 releases of 20 small pure-Python projects; planted changes that are the project's own inert ones; 6 against 4 false alarms is within the intervals and comes from one project, whose rewritten `pyproject.toml` was noticed before the freeze; and one honest rebuilder alone did no worse than the quorum on false alarms (5 of 40) and on planted changes (40 of 40) here, so what the quorum adds on this set is the removal case (20 of 20 held against 19 of 20) and the protection against a lying rebuilder, which alone gets all 40 planted changes approved. Codex recounted the first stage and then the complete file (892 rows, 4,975 calls) with 0 mismatches against the tables and the ledger; it found that the note under the outcome table still gave the definition of liar exposure from before D-057, which was corrected (one sentence, no figure changed). `STATUS.md` and D-058 have the full account.

**Cost by agent.** The figures per agent of the test set are in the bullet "Cost" above, at batch prices: rebuilder A is `claude-sonnet-5-5`, rebuilder B `gpt-6.2-sol`, rebuilder C `gemini-4-hydrogen` and the quorum model `claude-fable-5-2`. The release agent, the gate and the tools call no model. `python verification/cost_by_role.py <runs.jsonl> --variant <name>` prints these figures for any run, and `python verification/held_differences.py <runs.jsonl> --cases <cases.jsonl> --variant <name>` checks, with no model, which held differences of genuine releases a tool could explain. The test set was run in the container (the `runner-live` service), and the test suite and the offline replay of its matrix pass there too (`verification/report.md`, rows 16).

## Mock mode and the smoke test

```
make eval-mock       # whole matrix with the mock model into output/mock/; about 2 minutes
make smoke           # same matrix into smoke-test/mock/, then smoke-test/report.md and token-counts.json
make estimate-cost   # writes smoke-test/cost-estimate.md from the logged runs and configs/models.yaml
```

The mock model is a rule-based stand-in with no network access. It labels a difference from structured features and a few keywords. It is deliberately gullible: it obeys injected notes that tell it to mark a change harmless (D-010), so the floor rule has something to catch. `make smoke` also runs the integration tests, the clean-clone check and the demo, which makes it slow. The 12-case toy sample in `smoke-test/agent/` (configured by `configs/smoke.yaml`) was run in `agent` mode, where model prompts were answered by stand-in agents instead of a provider.

`make eval-mock-real` does the same for the real development set, into `smoke-test/mock-real/`; it needs `make fetch-real` first. `make eval-mock-real-heldout` runs the held-out matrix with the mock model into `smoke-test/mock-real-heldout/`, which is not committed; `make eval-mock-real-heldout2` does the same for the second held-out set and writes `smoke-test/cost-estimate-real-heldout2.md`.

Two more samples were answered by stand-in agents: `smoke-test/agent-real/` (29 development cases, `configs/smoke-real.yaml`) and `smoke-test/agent-real-heldout/` (18 held-out cases, `configs/smoke-real-heldout.yaml`). They cover every case in which the floor rule decides no difference (`python -m eval.pick_undecided` lists them, and a test checks the configs). In every other case a floor-covered difference means hold whatever a model answers. They are stand-in answers, not results. `smoke-test/README.md` says what they show and what they do not. One miss belongs here: after D-043 and before D-044, the removal case r040 shipped in the development sample, because the judge cleared the left-out `youdp.c` with a guess that the dist step leaves out such files, while the published `Makefile.am` lists it. D-044 was made because of that, and the sample was answered again with the new prompts; the earlier run is kept in the history.

`smoke-test/` holds the mock matrix, the mock run of the real development set, the three stand-in samples, token counts and cost estimates for the real run. See `smoke-test/README.md`, `smoke-test/report.md`, `smoke-test/cost-estimate.md` and `smoke-test/cost-estimate-real.md`. None of it is an evaluation result.

## Model modes and configuration

`RQ_LLM_MODE` selects how every agent gets model answers:

| Mode | Behaviour | Network |
|---|---|---|
| `mock` (default) | Deterministic rule-based stand-in | No |
| `agent` | Reads answers from `smoke-test/agent/responses/`; an unanswered prompt is written to `pending/` and the case is marked pending | No |
| `live` | Calls the provider | Yes |
| `record` | Calls the provider and saves each response under `data/replay/` | Yes |
| `replay` | Reads saved responses from `data/replay/`; a missing response is an error, never a silent live call | No |
| `batch` | Reads recorded answers from `data/batch/responses/`; an unanswered prompt is written to `data/batch/pending/` and the case is marked pending. `python -m eval.run_batch` sends the waiting prompts through the providers' batch interfaces and runs the evaluation again (D-045) | Only the driver, never an agent |

`live` and `record` refuse to run unless a human has set `RQ_ALLOW_LIVE=1`, and the batch driver contacts a provider only then. Nothing in the Makefile or the code sets it. Spend is added to a ledger: a live call raises `BudgetExceeded` when the total reaches `RQ_MAX_USD`, and the batch driver refuses to submit what would pass it. The provider libraries are in `requirements-live.txt` (pinned), which `make setup` does not install and the Docker image does. The requests are also tested against the providers' SDKs offline (D-047).

### Batch runs

```
make batch-selftest                    # free and offline: the stand-in answers through the batch path; decisions must equal a mock run's
make eval-batch                        # paid: the test set matrix (configs/eval-real-heldout3.yaml) into output/results/test-set/
make eval-batch BATCH_CONFIG=configs/eval-real.yaml BATCH_OUT=output/runs/development-set           # the development set (not reported)
make eval-batch BATCH_CONFIG=configs/eval-real-heldout2.yaml BATCH_OUT=output/runs/well-known-set   # the well-known set (not reported)
make eval-batch BATCH_SERIES=rep2 BATCH_OUT=output/results/test-set-rep2 BATCH_ARGS="--only TS1-floor-on,TS1-floor-off,TS2"
```

The paid targets do nothing with a provider unless a human has set `RQ_ALLOW_LIVE=1` and `RQ_MAX_USD` in the environment. The driver (`src/eval/run_batch.py`) runs the evaluation, collects the prompts that have no recorded answer, submits them as batch jobs per provider and model, waits, records the answers with the provider's token counts and the cost, and repeats until nothing is pending: three or four rounds, each a wait of minutes to hours. Requests are billed at half the standard price. A prompt that is sent more than once in a round and is long enough for its provider to cache is sent once first and its other copies afterwards, so they can read the cache (D-046). Each call has its own answer: a second series (`BATCH_SERIES`) makes every call again, which is how repetitions are run. An interrupted run resumes its jobs when the same command is started again, and a run whose answers are all recorded replays with no network and no key, which is how its tables are reproduced. `--provider fake` is the self-test; its rows say `batch-fake` and are not results.

Main environment variables, read at call time:

| Variable | Default | Meaning |
|---|---|---|
| `RQ_LLM_MODE` | `mock` | Model mode, see above |
| `RQ_ALLOW_LIVE` | unset | Must be `1` for `live` and `record`, and for the batch driver to contact a provider |
| `RQ_MAX_USD` | unset | Spending cap in USD for live calls; required by the batch driver before it contacts a provider |
| `RQ_BATCH_DIR` | `data/batch` | Waiting prompts, recorded answers, job state and the spending ledger of `batch` mode |
| `RQ_BATCH_SERIES` | empty | Name of a batch run; calls under another series never share an answer (`--series`) |
| `RQ_PROMPT_CACHE` | unset | `1` asks for prompt caching in `live` and `record` (the batch driver decides by itself, D-046) |
| `RQ_POLICY` | `quorum_verified` | Quorum policy |
| `RQ_FLOOR` | on | `0`, `false`, `off` or `no` switches the floor rule off |
| `RQ_FLOOR_FOLLOWUP` | off | `1` makes the quorum agent send follow-ups and a judge call for a difference the floor rule has already decided (D-033); by default it does not (D-036). The harness pins it per variant |
| `RQ_REGENERATE` | on | `0` turns the `autoreconf` recipe off, so the six autotools releases are rebuilt as tracked files (D-043) |
| `RQ_TOOLCHAINS` | `output/artifacts/real/toolchains` | Where the unpacked autotools toolchains are looked for |
| `RQ_M4` | unset | Path of a GNU m4 (1.4.8 or later) for the `autoreconf` recipe; otherwise `gm4`, `m4` or `/usr/bin/m4` is searched |
| `RQ_COMPARE_PROFILE` | `exact` | Comparison profile; `release` ignores mtime, owner, group, non-executable permission bits and directory entries (used for the real set) |
| `RQ_TEST_CONTROLS` | unset | `1` lets the rebuilders accept fault-mode control messages from the harness |
| `RQ_KEY_DIR` | `output/keys` | The key set: `<principal>.key` files and `trust.json` (D-050) |
| `RQ_KEY_FILE` | unset | One private key file, used in place of `<RQ_KEY_DIR>/<name>.key` |
| `RQ_TRUST_FILE` | `<RQ_KEY_DIR>/trust.json` | The trust file with every principal's public key |
| `RQ_AUTH_MAX_AGE` | `300` | Seconds a request's `sent_at` may differ from the receiver's clock; also how long message ids are remembered against replays |
| `RQ_REBUILDER_TIMEOUT` | `60` | Seconds the quorum agent waits for each rebuilder |
| `RQ_QUORUM_TIMEOUT` | `600` | Seconds the release agent waits for the quorum agent |
| `RQ_GATE_TIMEOUT` | `30` | Seconds the quorum agent waits for the gate to acknowledge |
| `RQ_REBUILD_CACHE` | on | `0` disables the in-process rebuild cache |
| `RQ_MODEL_<ROLE>` | from `configs/models.yaml` | Model for a role, for example `RQ_MODEL_QUORUM` |
| `RQ_MODELS_FILE` | `configs/models.yaml` | Model and price file |
| `RQ_MOCK_GULLIBLE` | on | `0` makes the mock model ignore injected notes |
| `RQ_PORT_OFFSET` | `0` | Added to every agent port |
| `RQ_<AGENT>_URL` | `http://127.0.0.1:<port>` | Override one agent's URL, for example `RQ_GATE_URL` |
| `RQ_OUT` | `output/` | Output root |
| `RQ_LOG_DIR` | `<RQ_OUT>/logs` | Where logs and traces are written |
| `RQ_ARTIFACTS` | `output/artifacts` | Git repositories, tarballs and rebuild work areas |
| `RQ_REPLAY_DIR` | `data/replay` | Recorded responses |
| `RQ_AGENT_DIR` | `smoke-test/agent` | Pending prompts and answers for `agent` mode |

`configs/models.yaml` sets, for each role, the provider, the model and the request settings (`effort`, how much the model reasons before it answers, and `max_tokens`), and holds the price table in USD per million tokens with the cache prices, the batch discount and the caching settings. The humans chose the models on 29 November 2026: `claude-fable-5-2` for the quorum agent, `claude-sonnet-5-5` for rebuilder A, OpenAI's `gpt-6.2-sol` for rebuilder B and Google's `gemini-4-hydrogen` for rebuilder C, with keys in `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and `GEMINI_API_KEY`. None of these models accepts a fixed temperature, and all reason before they answer (D-047). `configs/models-standin.yaml` holds the placeholder names the stand-in samples were recorded under; `RQ_MODELS_FILE=configs/models-standin.yaml` replays them.

## Reproducing

```
make verify                          # make test, then the clean-clone check in mock mode
verification/clean_clone.sh mock     # the clean-clone check alone
```

`verification/clean_clone.sh` clones the committed state of the repository into a temporary directory, runs `make setup`, `make test` and `make eval-mock` there, and compares the regenerated `tables.md` with the committed `smoke-test/mock/tables.md`. The clone runs under `env -i` with only `PATH`, `HOME`, `LANG`, `TMPDIR` and `PYTHON`, so no keys or `RQ_` variables from the caller reach it. It refuses to run if tracked files have uncommitted changes, unless `ALLOW_DIRTY=1`. Its `replay` mode targets the legacy toy evaluation. Use the [paper's replay instructions](paper/README.md#reviewer-artifacts) for the reported matrix. `verification/report.md` lists each acceptance check with the command that was run.

## Docker

Docker is the reference environment (D-048). One image, pinned by digest, runs the tests, the mock evaluations, the demo, the batch runs and the six agents, so a result does not depend on what is installed on the host.

```
make docker-build                    # about 2 minutes the first time
make docker-test                     # make test, in the container
make docker-fetch-real               # real releases and toolchains (network)
make docker-eval-mock                # toy matrix, mock mode
make docker-eval-mock-real           # real development set, mock mode
make docker-eval-mock-real-heldout   # held-out set, mock mode
make docker-eval-mock-real-heldout2  # second held-out set (well-known libraries), mock mode
make docker-fetch-dev2 docker-testset-dev2 docker-fetch-heldout3 docker-testset-heldout3   # the two sets of D-057
make docker-eval-mock-real-heldout3  # third held-out set, mock mode
make docker-batch-selftest           # the batch path with the fake provider
make docker-demo                     # the six-agent demo
make docker-run DOCKER_CMD="python -m eval.metrics --help"
```

`make docker-<target>` runs `make <target>` in the `runner` service on this checkout, as your user, so results land in the working tree. The test sets and the unpacked toolchains live in the Docker volume `rebuild-quorum_rq-artifacts`, not in `output/artifacts`, so artifacts derived in the container never mix with any derived on the host.

The six agents as six services, after the one-shot `keys` service has written their keys into Docker volumes (one per private key, kept across restarts, removed by `docker compose down -v`):

```
make docker-up
make docker-case CASE=c059
make docker-down
```

None of these targets can call a model: they get no API key and compose does not open `.env` for them.

The run with the configured models uses the `runner-live` service. It is the only service that gets the API keys, which compose loads from `.env` (git-ignored) into that container alone, and it starts only when a person names it:

```
RQ_ALLOW_LIVE=1 RQ_MAX_USD=<cap in USD> make docker-eval-batch         # paid: the test set matrix (the default BATCH_CONFIG)
make docker-eval-batch                                                 # free: replays the recorded answers
```

The live switch and the spending cap must be set in the shell that runs `make`; a value for either in `.env` is not used, and no file in this repository gives the switch a value. The batch driver keeps its waiting prompts, job state and recorded answers in `data/batch/` in the checkout, so a stopped run goes on where it was when the same command is started again (see "Batch runs" above).

A rebuild of an autotools release runs `autoreconf` inside a bubblewrap sandbox (D-043). In a container this needs `docker/seccomp-sandbox.json`: Docker's default seccomp profile plus five system calls (`clone`, `mount`, `pivot_root`, `umount2`, `unshare`). No capability is added and no container is privileged. On a new host, check the sandbox before trusting any result:

```
make docker-run DOCKER_CMD="python -m rebuild.autoreconf --require"
```

It exits 1 if the sandbox does not work there. The rebuild would then fall back to the tracked files and the evidence of the six autotools releases would differ.

The container is the one environment the results come from (D-056): the sandbox of the autotools rebuild exists only there, so on any other system those releases are rebuilt as tracked files and the recorded answers of the real matrices replay completely only in the container. Checked on linux/arm64 (Docker engine 27.5.1). On linux/amd64 the image builds and the tests pass under emulation, but the sandbox could not be checked there, because the emulator lacks a system call bubblewrap needs; a native amd64 host has not been tried.

Without Docker, `make setup` builds a virtualenv from the same pinned `requirements.txt`, and

```
PYTHONPATH=src .venv/bin/python -m scripts.run_local
```

starts all six agents on localhost (`--port-offset`, `--log-dir` and `--agents` are optional) and stops them on exit. The provider SDKs of `requirements-live.txt` are then installed by hand (`.venv/bin/python -m pip install -r requirements-live.txt`).

## Scope, assumptions and limitations

Assumptions:

- At most one rebuilder lies. No evaluation run has two lying rebuilders; two that hide a difference are still held (unit test `test_3_two_liar_clean_on_malicious_still_holds`), and other joint lies are untested.
- The quorum agent, the gate and the location of the published tarball are trusted.
- Toy projects with planted differences, and two small sets of real releases with planted differences and left-out files, stand in for real attacks.
- A payload that is committed to git reproduces cleanly and is out of scope.
- The test-control hook exists for evaluation only and is off by default.

Limitations:

- The three toy projects were written for this work. There are also two small real sets: a development set of four projects and 16 releases, and a held-out set of five projects and 12 releases. Their malicious changes are planted by us, one per release and simple, and projects are rebuilt as their tracked files, plus a pinned `autoreconf` for six. They show how the system treats real packaging noise. They do not show how the system behaves on a real attack or on large projects.
- The three rebuilders share the comparison tool, so a bug in `compare.py` would affect all of them. Their implementations and prompts were written separately (D-017), and the three were produced with models from one provider (D-017), so the independence is of implementation, not of vendor.
- The false alarms that the floor rule causes on harmless changes to build files are measured by S8 and by the real set (D-018, D-028), but the measurement is visible only with real models: the mock model holds every such case. In the development set none of the 16 genuine releases has a floor-covered difference (4 before D-043), and in the held-out set 3 of 12 have (5 before), so with the floor rule on those 3 are held whatever the models say.
- The six autotools releases (uredir 3.0 to 3.3, fping 5.1 and 5.2) are rebuilt with a pinned `autoreconf` (D-043), which runs perl, shell and the m4 macros of the git checkout, so a malicious commit could run code inside the sandbox. The sandbox blocks the network and writes outside its work directory but does not restrict reads. The reported run was made in the project's container, whose Linux `bwrap` sandbox is checked on linux/arm64 only (D-048); there is no other sandbox, so outside the container the recipe is not available (D-056). The toolchain packages are pinned by sha256 as downloaded, not checked against a signature. Byte identity was observed in the project's container (GNU m4 1.4.19, perl 5.40.1, linux/arm64): the genuine uredir releases differ from their rebuild only in tracked files left out of the tarball, and the fping releases in those plus `doc/fping.8`; another m4 or perl may give other bytes. Without the sandbox, m4, perl or toolchains, or with `RQ_REGENERATE=0`, the rebuild is the tracked files and the six releases are held by the floor rule, as is any project whose toolchain cannot be pinned. `doc/fping.8`, which `make dist` writes from a pod file, stays an added difference.
- packaging 23.2, 24.0 and 24.1 are held: each sdist carries two stray `tests/.pytest_cache` files (930,440 and 1,041,734 bytes) that are not in git and are too large to show a model in full. A special rule for pytest caches was not added, because it would have been written from held-out data.
- A removed difference is never floor-covered (D-034), so a deleted file, or a whole directory missing from the tarball (D-039), is cleared or held by the models alone. A directory is judged from a list of file names, not content. The removal cases (D-042) are blunt: they leave out one whole code file, and none of the nine projects has a file whose absence silently weakens a check. A model sees at most the first 1,000 characters of a removed file. Eight of the nine are decided by the models (h028 by the floor rule). The build-file lines of D-044 have the limits described under Real test set.
- A metadata difference is covered by the floor rule only on a build path (D-041), so an executable bit that changed on a file outside the build paths is judged by the models. This was made after the held-out sample had been read and has no held-out check; the colorama development cases exercise it.
- The build-path patterns treat any directory named `packaging` as a build directory, so in the project named packaging every file under `src/packaging/` counts as a build path. No genuine packaging difference is under that directory, but two planted held-out cases (h010, h016) and their injection copies (h023, h004) are decided by the floor rule for that reason.
- No follow-up or judge call is made for a difference the floor rule has decided (D-036). This departs from the original brief's policy and changes no decision. `RQ_FLOOR_FOLLOWUP=1` restores the calls. The model's explanation of a floor-covered difference is not collected by default.
- The quorum agent holds no rebuild of its own, so every rebuilt-side fact (the rebuilt content of a difference, and whether a claimed difference exists at all) rests on two rebuilders agreeing. A fabricated claim that carries a correct published hash cannot be refuted without rebuilding (D-013). One lying rebuilder cannot get a release approved by adding, omitting or rewording a claim, but it can force a hold: a fabricated claim leaves it the only trusted report, every rebuilder ends up an outlier and the verdict does not say which one lied. Two rebuilders that tell the same lie about the rebuilt side, such as the same doctored hunk, are two trusted reports, and the honest third becomes the outlier; by the policy's rules that could get a release approved, but no run or test has this case (two rebuilders that only hide a difference are still held, `test_3_two_liar_clean_on_malicious_still_holds`).
- Messages are signed (D-050) but not encrypted: the agents talk plain HTTP, with no TLS, so anyone who can read the traffic reads every message. On one host under one user every process can read every key file, so the keys keep the agents apart only with one user or one container per agent. A compromised quorum agent can sign any verdict, and whoever holds the harness key can announce any release and, with test controls on, set fault modes. The canonical form that the signatures cover is tested only between Python implementations (`docs/nlip-gaps.md`, G-02).
- The providers have been called in a pilot, in a first run of the real development matrix, in its re-run after D-052, on the second held-out set and on `heldout3`; only the run on `heldout3` is reported (see "Results"). Apart from that, the requests of the three provider adapters are tested against the providers' SDKs offline, with canned responses that follow the documentation (D-047). The repetitions, the toy matrix and the held-out set have not been run.
- A rebuilder that only mislabels (`liar_harmless`) is overruled by the judge, but is not marked as an outlier, because its evidence is true.

## Documents

- `docs/message-profile.md`: the NLIP message profile and agent contract.
- `docs/nlip-gaps.md`: what NLIP and its SDK left open, with workarounds.
- `docs/decisions.md`: decisions and corrections, numbered D-001 onward.
- `docs/video-script.md`: script for the demo video.
- `paper/`: report draft in LaTeX, in `paper/Hackathon/`. `cd paper/Hackathon && tectonic main.tex` builds `paper/Hackathon/main.pdf`; it reports the test set `heldout3` (see `paper/README.md`).
- `data/real/README.md`: the real test sets (development and held-out), their provenance and how they are fetched.
- `smoke-test/README.md`, `smoke-test/report.md`, `smoke-test/cost-estimate.md`, `smoke-test/cost-estimate-real.md`: the Stage A smoke test and the cost estimates.
- `verification/report.md`: acceptance checks.
- `STATUS.md`: current state.

## License

Apache License 2.0. See `LICENSE`.
