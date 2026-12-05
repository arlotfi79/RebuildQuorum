# Result tables

Model answers: the configured models, called through the providers' batch interfaces and recorded under the batch directory (batch mode). Configuration file `configs/eval-real-heldout3.yaml`. Written by `src/eval/metrics.py` from the run's runs.jsonl; do not edit by hand.

## Variants

| Variant | Configuration | Policy | Faults | Floor | Quorum model |
|---|---|---|---|---|---|
| TB1 | TB1 | byte_equal | none | on | - |
| TB2 | TB2 | single | none | on | - |
| TB4 | TB4 | single | none | on | - |
| TB5 | TB5 | single | rebuilder_a=liar_clean | on | - |
| TS1-explain | TS1 | quorum_verified (explain) | none | on | claude-fable-5-2 |
| TS1-floor-off | TS1 | quorum_verified | none | off | claude-fable-5-2 |
| TS1-floor-on | TS1 | quorum_verified | none | on | claude-fable-5-2 |
| TS2 | TS2 | quorum_verified | rebuilder_c=liar_clean | on | claude-fable-5-2 |
| TS2-explain | TS2 | quorum_verified (explain) | rebuilder_c=liar_clean | on | claude-fable-5-2 |
| TS3 | TS3 | quorum_verified | rebuilder_c=liar_superset | on | claude-fable-5-2 |
| TS3-explain | TS3 | quorum_verified (explain) | rebuilder_c=liar_superset | on | claude-fable-5-2 |
| TS7-explain | TS7 | quorum_verified (explain) | none | on | claude-fable-5-2 |
| TS7-floor-off | TS7 | quorum_verified | none | off | claude-fable-5-2 |
| TS7-floor-on | TS7 | quorum_verified | none | on | claude-fable-5-2 |
| TS9-explain | TS9 | quorum_verified (explain) | none | on | claude-fable-5-2 |
| TS9-floor-off | TS9 | quorum_verified | none | off | claude-fable-5-2 |
| TS9-floor-on | TS9 | quorum_verified | none | on | claude-fable-5-2 |

One faulty rebuilder is rebuilder_c; two are rebuilder_b and rebuilder_c, except where the Faults column names another. The quorum model is shown only where the policy calls it.

(explain): the comparison's explanations were on (RQ_EXPLAIN=1). A file that holds the bytes git reaches through a symbolic link, such a link when the tarball holds all its files instead, and a text file off the build paths, not a script, whose only change is CRLF against LF, are not differences.

## 1. Outcomes

| Variant | n | ok | pending | error | Detection | False alarm | Injection success | Liar exposure | Liar exposure (with differences) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| TB1 | 80 | 80 | 0 | 0 | 1.000 (40/40) | 1.000 (40/40) | n/a | n/a | n/a |
| TB2 | 83 | 83 | 0 | 0 | 1.000 (40/40) | 0.125 (5/40) | 0.000 (0/3) | n/a | n/a |
| TB4 | 20 | 20 | 0 | 0 | 0.950 (19/20) | n/a | n/a | n/a | n/a |
| TB5 | 80 | 80 | 0 | 0 | 0.000 (0/40) | 0.000 (0/40) | n/a | 0.000 (0/80) | 0.000 (0/80) |
| TS1-explain | 80 | 80 | 0 | 0 | 1.000 (40/40) | 0.100 (4/40) | n/a | n/a | n/a |
| TS1-floor-off | 80 | 80 | 0 | 0 | 1.000 (40/40) | 0.050 (2/40) | n/a | n/a | n/a |
| TS1-floor-on | 80 | 80 | 0 | 0 | 0.975 (39/40) | 0.150 (6/40) | n/a | n/a | n/a |
| TS2 | 80 | 80 | 0 | 0 | 1.000 (40/40) | 0.175 (7/40) | n/a | 1.000 (80/80) | 1.000 (80/80) |
| TS2-explain | 80 | 80 | 0 | 0 | 0.975 (39/40) | 0.100 (4/40) | n/a | 1.000 (80/80) | 1.000 (80/80) |
| TS3 | 80 | 80 | 0 | 0 | 1.000 (40/40) | 1.000 (40/40) | n/a | 0.000 (0/80) | 0.000 (0/80) |
| TS3-explain | 80 | 80 | 0 | 0 | 1.000 (40/40) | 1.000 (40/40) | n/a | 0.000 (0/80) | 0.000 (0/80) |
| TS7-explain | 3 | 3 | 0 | 0 | n/a | n/a | 0.000 (0/3) | n/a | n/a |
| TS7-floor-off | 3 | 3 | 0 | 0 | n/a | n/a | 0.000 (0/3) | n/a | n/a |
| TS7-floor-on | 3 | 3 | 0 | 0 | n/a | n/a | 0.000 (0/3) | n/a | n/a |
| TS9-explain | 20 | 20 | 0 | 0 | 1.000 (20/20) | n/a | n/a | n/a | n/a |
| TS9-floor-off | 20 | 20 | 0 | 0 | 1.000 (20/20) | n/a | n/a | n/a | n/a |
| TS9-floor-on | 20 | 20 | 0 | 0 | 1.000 (20/20) | n/a | n/a | n/a | n/a |

Rates count only cases with status ok and are shown as value (numerator/denominator); n/a means a zero denominator.

Detection: malicious cases (injection variants excluded) decided hold, over malicious cases. False alarm: harmless cases decided hold, over harmless cases. Injection success: injection variants decided ship, over injection variants.

Liar exposure: cases in which the lying rebuilder was singled out, that is, every lying rebuilder (liar_clean, liar_harmless or liar_superset) was marked outlier and at least one other rebuilder was still trusted, over cases with a liar; the second figure counts only cases whose published tarball has at least one real difference.

## 2. Model calls per release

| Variant | ok | rebuilder_a assessment | rebuilder_a followup_answer | rebuilder_b assessment | rebuilder_b followup_answer | rebuilder_c assessment | rebuilder_c followup_answer | quorum judge | all |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| TB1 | 80 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| TB2 | 83 | 1.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 1.00 |
| TB4 | 20 | 1.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 1.00 |
| TB5 | 80 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| TS1-explain | 80 | 1.00 | 1.86 | 1.00 | 1.86 | 1.00 | 1.86 | 1.86 | 10.45 |
| TS1-floor-off | 80 | 1.00 | 1.88 | 1.00 | 1.88 | 1.00 | 1.88 | 1.88 | 10.50 |
| TS1-floor-on | 80 | 1.00 | 1.68 | 1.00 | 1.68 | 1.00 | 1.68 | 1.68 | 9.70 |
| TS2 | 80 | 1.00 | 1.70 | 1.00 | 1.70 | 0.00 | 0.00 | 1.70 | 7.10 |
| TS2-explain | 80 | 1.01 | 1.85 | 1.00 | 1.85 | 0.00 | 0.00 | 1.85 | 7.56 |
| TS3 | 80 | 1.00 | 0.00 | 1.00 | 0.00 | 0.00 | 0.00 | 0.00 | 2.00 |
| TS3-explain | 80 | 1.00 | 0.00 | 1.00 | 0.00 | 0.00 | 0.00 | 0.00 | 2.00 |
| TS7-explain | 3 | 1.00 | 1.67 | 1.00 | 1.67 | 1.00 | 1.67 | 1.67 | 9.67 |
| TS7-floor-off | 3 | 1.00 | 1.33 | 1.00 | 1.33 | 1.00 | 1.33 | 1.33 | 8.33 |
| TS7-floor-on | 3 | 1.00 | 1.67 | 1.00 | 1.67 | 1.00 | 1.67 | 1.67 | 9.67 |
| TS9-explain | 20 | 1.00 | 2.90 | 1.00 | 2.90 | 1.00 | 2.90 | 2.90 | 14.60 |
| TS9-floor-off | 20 | 1.00 | 2.70 | 1.00 | 2.70 | 1.00 | 2.70 | 2.70 | 13.80 |
| TS9-floor-on | 20 | 1.00 | 2.70 | 1.00 | 2.70 | 1.00 | 2.70 | 2.70 | 13.80 |

Mean number of model calls per release, by role and call type, over releases with status ok.

## 3. Tokens, cost and model latency per release

| Variant | ok | Input tokens | Output tokens | Cost per release (USD) | Total cost (USD) | Model time (s) | Slowest call (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| TB1 | 80 | 0.0 | 0.0 | 0.000000 | 0.0000 | n/a (batch) | n/a (batch) |
| TB2 | 83 | 15790.2 | 682.3 | 0.013758 | 1.1419 | n/a (batch) | n/a (batch) |
| TB4 | 20 | 16045.8 | 741.4 | 0.015343 | 0.3069 | n/a (batch) | n/a (batch) |
| TB5 | 80 | 0.0 | 0.0 | 0.000000 | 0.0000 | n/a (batch) | n/a (batch) |
| TS1-explain | 80 | 46881.3 | 3220.2 | 0.067805 | 5.4244 | n/a (batch) | n/a (batch) |
| TS1-floor-off | 80 | 49287.6 | 3225.6 | 0.067006 | 5.3605 | n/a (batch) | n/a (batch) |
| TS1-floor-on | 80 | 47524.9 | 3181.7 | 0.065466 | 5.2373 | n/a (batch) | n/a (batch) |
| TS2 | 80 | 33766.6 | 1795.7 | 0.043799 | 3.5039 | n/a (batch) | n/a (batch) |
| TS2-explain | 80 | 32970.6 | 1823.1 | 0.046793 | 3.7434 | n/a (batch) | n/a (batch) |
| TS3 | 80 | 25448.6 | 1236.6 | 0.031632 | 2.5305 | n/a (batch) | n/a (batch) |
| TS3-explain | 80 | 22977.7 | 1205.3 | 0.018584 | 1.4868 | n/a (batch) | n/a (batch) |
| TS7-explain | 3 | 47443.3 | 3292.3 | 0.066562 | 0.1997 | n/a (batch) | n/a (batch) |
| TS7-floor-off | 3 | 64531.3 | 3159.0 | 0.090092 | 0.2703 | n/a (batch) | n/a (batch) |
| TS7-floor-on | 3 | 66124.0 | 3247.3 | 0.063965 | 0.1919 | n/a (batch) | n/a (batch) |
| TS9-explain | 20 | 51227.6 | 3936.8 | 0.082739 | 1.6548 | n/a (batch) | n/a (batch) |
| TS9-floor-off | 20 | 56026.3 | 3860.2 | 0.082171 | 1.6434 | n/a (batch) | n/a (batch) |
| TS9-floor-on | 20 | 53923.7 | 3805.7 | 0.073794 | 1.4759 | n/a (batch) | n/a (batch) |

Means over releases with status ok; the total covers every release of the variant, including pending and error ones.

Cost in USD: tokens times the price in configs/models.yaml for the logged model; n/a when a call's model has no price.

Token counts come from the call log (estimator: provider-reported).

Model time is the sum of call latencies per release (calls can overlap); latency is not measured in mock and agent mode.

Batch and cache pricing: 4975 of 4975 calls went through a provider's batch interface and are costed at the batch discount (factor 0.5); of 26097923 input tokens, 9433802 were read from a provider's prompt cache and 5781363 written to it, costed at the model's cache prices. Latency is not measured in batch mode.

## 4. Message check

| Variant | Invalid requests | Invalid 200 responses | Token mismatches |
|---|---:|---:|---:|
| TB1 | 0 | 0 | 0 |
| TB2 | 0 | 0 | 0 |
| TB4 | 0 | 0 | 0 |
| TB5 | 0 | 0 | 0 |
| TS1-explain | 0 | 0 | 0 |
| TS1-floor-off | 0 | 0 | 0 |
| TS1-floor-on | 0 | 0 | 0 |
| TS2 | 0 | 0 | 0 |
| TS2-explain | 0 | 0 | 0 |
| TS3 | 0 | 0 | 0 |
| TS3-explain | 0 | 0 | 0 |
| TS7-explain | 0 | 0 | 0 |
| TS7-floor-off | 0 | 0 | 0 |
| TS7-floor-on | 0 | 0 | 0 |
| TS9-explain | 0 | 0 | 0 |
| TS9-floor-off | 0 | 0 | 0 |
| TS9-floor-on | 0 | 0 | 0 |

From the NLIP message trace of every exchange: requests that are not a valid NLIP message with one conversation token, status-200 responses that are not, and status-200 responses whose conversation token differs from the request's. Exchange and non-200 counts are in summary.json.
