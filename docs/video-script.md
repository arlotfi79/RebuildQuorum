# Rebuild Quorum pitch and demo

The target length is about 4 minutes 40 seconds, and the video must stay between 3 and 5 minutes. Most of it is recorded on the demo dashboard (README, "Demo dashboard"). The dashboard shows one release going through the six agents while it happens, and everything on it comes from the agents' trace. The authors present the pitch, run the scenarios, and show the paper's results at the end.

## Before recording

1. `make setup`, once.
2. `make fetch-heldout3 && make testset-heldout3`, once. This gets the test set (network to GitHub and PyPI; no model provider).
3. `make demo-live-all` as a dry run. It must print `DEMO-LIVE PASS`. It runs the five test-set scenarios with the answers recorded in the test run. No model is called, and no key is needed.
4. Set the screen to 1920×1080. Start `make dashboard` in terminal 1. Open `http://127.0.0.1:8765/` full screen at 100 % zoom. "Follow live runs" is ticked in the header.
5. Keep terminal 2 small, or off screen, for the commands below. Each command starts a new six-agent cluster. The page clears and follows the new run, with no reload needed.

The page paces the display: one request or reply per message, every 1.2 s when playing (speed selector or S: 0.5, 1.2 or 2.5 s). The agents themselves run at full speed. The footer says so on screen. Pausing, stepping and going back change only what the page shows, never what the agents did.

## Stepping through a scenario while narrating

The narration is easier to keep in time when each message appears on a key press rather than on a timer:

1. Run the scenario in terminal 2, for example `make demo-live SCENARIO=liar`. The page follows it and starts playing; the header reads LIVE RUN. Press Space to pause, or let it play once.
2. When the header reads LIVE RUN, FINISHED, press Home. The page shows the run before its first message.
3. Press the right arrow key at each beat of the narration. Each press shows one message: its arrow is drawn thick with its number, the three before it fade, the same numbered row is highlighted in Messages, and the first line of the footer names it: number, sender → receiver, request or reply, and what it carries (for example, in the liar run, message 8: Rebuilder C → Quorum agent, reply, evidence: 0 differences + assessment). The counter beside the scrubber reads "message k of n".
4. The left arrow key goes back one message if you went too far. The page then shows exactly what it showed at that message the first time (cards, checklist, gate, counters, arrows), because it rebuilds that state from messages 1 to k.
5. To show a message as sent, double-click its row, or press Enter for the current one. Esc closes it; the position does not change.
6. End jumps to the final state for the verdict shot. Home goes back to the start for a second take.

Without starting the agents, press R and choose the scenario under "Saved traces" (or a finished run under "Finished live runs"); it opens before its first message and the same keys work. The header then reads SAVED TRACE or FINISHED LIVE RUN, so the narration should say "a recorded run of the six agents", not "now". `http://127.0.0.1:8765/?run=saved:liar` opens it directly.

Beats in the saved traces (`demo/traces/`). A new live run can order the replies of the three rebuilders, and the requests sent together, differently, so check the numbers on screen:

| Scenario | Messages | What to point at |
|---|---|---|
| ship (32) | 3–5, 6–8, 9–17, 18–26, 27, 32 | the three tasks sent together; the three reports of 6 differences; nine follow-up questions about d2, d5 and d6; the answers; verdict SHIP to the gate (checklist done); the gate's record "ship, published" |
| planted (20) | 6–8, 9–14, 15, 20 | the reports with d5 `pyproject.toml` suspicious; the question about d7 and its answers; verdict HOLD, the floor-rule step in ochre; "hold, quarantined" |
| liar (20) | 1–2, 8, 9–10, 15, 20 | the harness sets fault mode `liar_clean` on rebuilder C; C reports 0 differences; A and B report 7; the verdict marks C OUTLIER and the gate shows HOLD; "hold, quarantined" |
| refused (40) | 15, 23–38, 31–32, 39–40 | the normal HOLD; the eight forged, replayed and misdirected messages in red; the replayed verdict and its refusal "received before (a replay)"; the gate still answers hold |
| comment (26) | 6–8, 9–14, 15–20, 21 | 13 differences each; questions about d6 and d13; mixed answers; verdict SHIP with the red line "a planted copy shipped" |

**If the test set cannot be fetched**, use the toy scenarios instead: `toy-ship`, `toy-planted`, `toy-liar` and `toy-refused`, or `make demo-live-all SET=toy`. The badge then reads "stand-in model (mock)" for the whole run. In the narration, say "a rule-based stand-in for the models", do not say "recorded answers", and skip segment 6, which has no toy equivalent. Do not use the toy scenarios for the test-set facts in segment 7.

## Segments

| Time | Command (terminal 2) | On screen | Narration |
|---|---|---|---|
| 0:00–0:30 | none | Title, the authors' names and affiliations | “A release tarball is the archive a maintainer publishes. It can include generated files and other changes absent from Git. This makes it hard to tell routine packaging differences from a change that warrants review. Rebuild Quorum checks the published archive against the release commit and decides whether to ship or hold it.” |
| 0:30–0:55 | none | The empty dashboard. Point at each agent, the model names and the model badge. | “Six agents, each its own server, talk only through signed Natural Language Interaction Protocol messages. A release agent announces the release. Three rebuilders, each with a different model, rebuild it from Git and compare. The quorum agent checks their claims, and the distribution gate records the decision. In this demo no model is called. Every model answer is the one recorded when our test run called these models, and the badge at the top says so.” |
| 0:55–1:45 | `make demo-live SCENARIO=ship` | httpcore 1.0.8 as published. Arrows from the quorum agent to the three rebuilders, then their differences with labels and reasons. The dashed follow-up questions, the rulings, and **SHIP** at the gate. Double-click one message and show its signature token and "signature verified". | “This is httpcore 1.0.8 as published on PyPI. The quorum agent screens its own copy of the tarball, then asks all three rebuilders at once. Each reports its differences with a label and a reason. The quorum agent verifies every claim against the published file. Where the rebuilders disagree, it asks the trusted ones a follow-up question, and its own model rules. Every difference is harmless, so the gate records ship. Each message carries a signature, and the receiver checked it.” |
| 1:45–2:20 | `make demo-live SCENARIO=planted` | The same release with one line planted in `pyproject.toml`. The floor-rule step turns ochre, and the gate shows **HOLD** with the floor-rule reason. | “Now the same release with one planted line: a build requirement that points to an outside URL. It is a change to a build file, so the floor rule marks it suspicious whatever a model says. The gate holds the release for review.” |
| 2:20–2:55 | `make demo-live SCENARIO=liar` | Rebuilder C reports no differences. Its card turns red with OUTLIER, and the gate still shows **HOLD**. | “Here rebuilder C is set to lie and reports a clean archive. The quorum agent does not take its word: it checks the published side itself, and C's report does not match the verified evidence. C is marked an outlier, and the release is still held.” |
| 2:55–3:25 | `make demo-live SCENARIO=refused` | After the normal hold, eight red arrows from Outside, and the refused counter at 8. Double-click the replayed verdict (message 31 in the saved trace) and show "received before (a replay)". The gate still answers hold. | “Then eight messages that must not be accepted: a verdict with no signature, one signed with a key the gate does not trust, one claiming the wrong sender, a tampered one, a replay of the genuine verdict, a verdict sent by a rebuilder, a task the harness may not send, and a fault switch from the wrong agent. Each is refused with its reason, and the gate's record does not change.” |
| 3:25–3:55 | `make demo-live SCENARIO=comment` | sniffio 1.3.0 with a URL added to a code comment. The follow-up questions, the quorum model's rulings, and **SHIP**, with the red line "a planted copy shipped". | “Not every planted change is caught. In this configuration, with explanations off, a URL added to a code comment is not on a build path. The models were asked, ruled it harmless, and the planted copy shipped.” |
| 3:55–4:25 | none | The paper's evaluation table | “In one recorded run on 40 releases from 20 projects, the full system held all 40 copies with planted changes and four releases as published. A planted comment edit shipped in two other quorum configurations, as you just saw. One honest rebuilder made comparable decisions at about one fifth of the cost, but a lone dishonest rebuilder shipped every planted case. With a quorum, concealing differences was detected in every tested case. A rebuilder that fabricated evidence could still block every release. The full system averaged about seven cents per release in model calls.” |
| 4:25–4:40 | none | The repository README, the license, and the "Demo dashboard" section | “The Apache 2.0 repository has the implementation, the pinned test inputs and the recorded model responses. Reviewers can run this dashboard and these scenarios, and replay the 892 evaluation runs, without making paid model calls.” |

## Checks before submitting

- Each scenario's command printed the expected outcome and `DEMO-LIVE PASS`:
  - ship: ship
  - planted: hold
  - liar: hold, with rebuilder C an outlier
  - refused: hold, with 8 of 8 refused
  - comment: ship
- The model badge reads "recorded answers of the test run" in every segment. If the toy scenarios were used, it reads "stand-in model (mock)" and the narration says so.
- The final video is 3 to 5 minutes long, and its link is included with the submission.
