# Source code

```
agents/     release/, quorum/, gate/, rebuilder_a/, rebuilder_b/, rebuilder_c/
common/     NLIP helpers, signatures and keys, access table, schemas, model client, provider adapters, prices, config
rebuild/    make_dist.py (deterministic tarball), compare.py (difference finder), the autoreconf recipe, tool-checked explanations
testset/    toy projects, planted changes, case generator, fetcher and case builder for the real sets
eval/       evaluation harness (run_eval.py), batch driver (run_batch.py), metrics
scripts/    run_local.py (starts the six agents), demo.py, auth_check.py, keys.py, the dashboard
```

## Agents

Each agent is a separate NLIP server process.

| Agent | Port | Role |
|---|---|---|
| Release agent | 8001 | Announces a release to the quorum agent and returns the quorum agent's reply |
| Quorum agent | 8002 | Delegates rebuilds, verifies evidence, questions disagreements, decides |
| Distribution gate | 8003 | Records the verdict and answers queries about it |
| Rebuilder A | 8011 | Regenerates the tarball, compares, explains differences (plain Python) |
| Rebuilder B | 8012 | Same contract, written separately, built on LangGraph |
| Rebuilder C | 8013 | Same contract, written separately, plain Python with a separate fault layer |

Every exchange between agents is one NLIP request and one NLIP response over `POST <agent url>/nlip/`. Every message is signed with its sender's Ed25519 key. An agent refuses a request that is unsigned, signed with the wrong key, addressed to another agent, too old, seen before, or not allowed by the access table. `docs/message-profile.md` is the full message profile, and `docs/nlip-gaps.md` lists what NLIP and its SDK left open.

## Quorum policies (`RQ_POLICY`)

| Policy | What it does |
|---|---|
| `quorum_verified` | The system under test. Verifies evidence, marks outliers, asks follow-up questions about disputed differences, and holds if any verified difference ends `suspicious` or if fewer than two rebuilders remain trusted and agree. |
| `majority_no_verify` | Baseline. No evidence check. Ships if a majority of rebuilders report nothing `suspicious`. |
| `single` | Baseline. Rebuilder A alone decides. |
| `byte_equal` | Baseline. Ships only if the published tarball is byte-identical to the rebuild. No model call. |

## Floor rule and explanations

The floor rule: an added or modified file can never be `harmless` on a model's word if it is on a build path, is executable, is binary, or was too long to show in full. A removed file is never covered; models judge removals.

With `RQ_EXPLAIN` on, a difference that one of four fixed, tool-checked explanations covers is taken out of the floor rule's reach: `dereferenced_symlink`, `line_endings`, `pyproject_static_version` and `description_from_tracked_files`. A model proposes no explanation.

Three more switches were added after the test set was seen. They are off by default and were off in the reported run: `RQ_TRACKED_RULE`, `RQ_PAIR_TRUST` and `RQ_STOCK`. `docs/message-profile.md` describes them.

## Environment switches

| Variable | Default | Meaning |
|---|---|---|
| `RQ_LLM_MODE` | `mock` | `mock`, `agent`, `live`, `record`, `replay` or `batch`. Only `live`, `record` and the batch driver can reach a provider |
| `RQ_ALLOW_LIVE` | unset | Must be `1` for `live` and `record`, and for the batch driver to contact a provider |
| `RQ_MAX_USD` | unset | Spending cap in USD against the ledger; required by the batch driver before it contacts a provider |
| `RQ_POLICY` | `quorum_verified` | Quorum policy |
| `RQ_FLOOR` | on | `0` switches the floor rule off |
| `RQ_EXPLAIN` | off | Switches explain or hold on; the harness sets it per variant |
| `RQ_COMPARE_PROFILE` | `exact` | `release` is used for real releases |
| `RQ_REGENERATE` | on | `0` turns the pinned `autoreconf` recipe off |
| `RQ_TEST_CONTROLS` | unset | `1` lets the rebuilders accept fault-mode control messages |
| `RQ_BATCH_DIR` | `data/batch` | Waiting prompts, recorded answers and the ledger |

`RQ_ALLOW_LIVE` and `RQ_MAX_USD` are read only from the shell that runs `make`. Fault modes for testing (`liar_clean`, `liar_superset`, `crash` and others) are honoured only when `RQ_TEST_CONTROLS=1`.
