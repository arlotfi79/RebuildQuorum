# Rebuild Quorum

**Rebuild Quorum: Verifying Release Tarballs against Git with Independent Agents over NLIP**

| Author | Affiliation | Email |
|---|---|---|
| Alireza Lotfi | Purdue University, West Lafayette, Indiana, USA | lotfia@purdue.edu |
| Subangkar Karmaker Shanto | Purdue University, West Lafayette, Indiana, USA | sshanto@purdue.edu |
| Imtiaz Karim | The University of Texas at Dallas, Richardson, Texas, USA | imtiaz.karim@utdallas.edu |
| Elisa Bertino | Purdue University, West Lafayette, Indiana, USA | bertino@purdue.edu |

Submission to the NDSS SafeOSE '27 hackathon, Area 5 (representative multi-agent use cases).

## What it does

A release tarball is uploaded separately from the git repository, and nothing forces the two to match. Part of the xz backdoor (CVE-2024-3094) was only in the release tarballs and not in git. Rebuild Quorum checks that gap. It does not detect a payload that is committed to git.

Six agents talk over NLIP (ECMA-430). Three separately written rebuilder agents each regenerate the tarball from git and compare it with the published one. A quorum agent checks their evidence itself, questions the rebuilders where they disagree, and decides ship or hold. A distribution gate records the verdict.

```
harness -> release agent -> quorum agent -> rebuilders A, B, C (in parallel)
                                         <- reports (evidence and assessment)
                            quorum agent -> rebuilders (follow-up questions, only on disagreement)
                            quorum agent -> distribution gate (verdict)
harness -> distribution gate (query the recorded decision)
```

Two rules hold throughout:

1. Tools find differences; a model only labels each one `harmless` or `suspicious`.
2. The quorum agent recomputes the evidence from the published tarball before it reads any explanation. A floor rule holds a changed build file, executable or binary whatever the models say.

`src/README.md` describes the agents, the policies and the switches.

## Quick start (no API key)

Requirements: Python 3.14, git and make.

```
make setup        # create .venv, install the pinned packages, generate the toy test set
make test         # unit and integration tests
make demo         # three releases end to end with a readable NLIP message trail
make auth-check   # forged, replayed and misdirected messages; all must be refused
```

Docker is the reference environment and needs only Docker and make on the host:

```
make docker-build
make docker-test
make docker-demo
```

`make docker-<target>` runs `make <target>` in a container that gets no API key.

## Demo dashboard

A local page that shows one release going through the six agents, one NLIP message at a time, live or replayed from a saved trace.

```
make dashboard                  # then open http://127.0.0.1:8765/
make demo-live SCENARIO=ship    # in a second terminal
```

`demo/README.md` is the guide.

## Result

The repository reports one run: the test set (40 releases of 20 projects, 103 cases, 17 variants, 892 case-runs), run once with the configured models in the project's container. It made 4,975 model calls and cost 34.17 USD.

| Configuration | Genuine releases held (of 40) | Planted changes held (of 40) |
|---|---:|---:|
| Byte comparison | 40 | 40 |
| One rebuilder alone | 5 | 40 |
| Quorum, floor rule on | 6 | 39 |
| Quorum, floor rule on, explanations on | 4 | 40 |

A rebuilder that hides the differences was singled out in 80 of 80 cases. A rebuilder that invents a difference was not singled out and blocked all 40 genuine releases. `output/README.md` has the full table and the files.

## Reproduce the result offline

The recorded model answers are in `data/batch/responses/`. This replays the run with no key and no provider call. It needs the network once, to fetch the pinned releases.

```
make docker-build
make docker-fetch-heldout3
make docker-testset-heldout3
mkdir -p output/runs/paper-replay/batch/responses
cp -R data/batch/responses/. output/runs/paper-replay/batch/responses/
make docker-run DOCKER_CMD="make eval-batch BATCH_OUT=output/runs/paper-replay BATCH_ARGS=--batch-dir=output/runs/paper-replay/batch"
python3 verification/compare_runs.py output/results/test-set/runs.jsonl output/runs/paper-replay/runs.jsonl
cmp output/results/test-set/tables.md output/runs/paper-replay/tables.md
cmp output/results/test-set/tables.tex output/runs/paper-replay/tables.tex
```

The expected result is 892 matching rows and identical tables.

A paid run starts only when a person names it and sets a cap: `RQ_ALLOW_LIVE=1 RQ_MAX_USD=<cap> make docker-eval-batch`. The API keys are read from `.env` (git-ignored) into that one container.

## Layout

```
src/            source code (src/README.md)
data/           test-set pins and case lists (data/real/README.md), toy projects, recorded model answers (data/batch/)
output/         the reported run (output/README.md); everything else there is generated and git-ignored
demo/           saved traces for the dashboard (demo/README.md)
verification/   tests and the scripts behind the reported numbers
configs/        evaluation matrices and the model table
docs/           message profile, NLIP gaps, decisions, video script
```

## Limits

- One repetition, on 40 releases of 20 small pure-Python projects. The set has no autotools release, so it does not cover the build mechanism of xz.
- The planted changes are this project's own inert ones, not real attacks.
- One planted change shipped in two configurations: a URL appended to a comment in sniffio 1.3.0.
- The three rebuilders share the comparison tool, so a bug in it would affect all of them.
- At most one rebuilder lies in any run. One lying rebuilder can force a hold on every release.
- Messages are signed but not encrypted.

## License

Apache License 2.0. See `LICENSE`.
