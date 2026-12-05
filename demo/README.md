# Demo dashboard: how to use it

The dashboard is a local web page that shows one release going through the six agents, one NLIP message at a time. You can watch a run while it happens, or replay any saved run from its log and step through it.

Everything on the page comes from the trace that the agents write. No model is called and no API key is needed. The page is served on your own machine only and loads nothing from outside.

All commands are run from the repository root.

## 1. Set up (once)

```
make setup
```

This is enough to replay the saved runs (section 2) and to run the toy scenarios.

To run the five test-set scenarios live (section 3), fetch the test set as well. This needs the network once, to clone the pinned repositories and download the pinned tarballs. It does not need Docker or a key.

```
make fetch-heldout3 && make testset-heldout3
```

## 2. Replay a saved run (no downloads needed)

The traces of all nine scenarios are in `demo/traces/`.

```
make dashboard
```

Open `http://127.0.0.1:8765/` in a browser. Press `R` (or the **Runs** button, top right) and choose a run. It loads before its first message. Then step through it with the controls in section 4.

To open one run directly at a given message:

```
http://127.0.0.1:8765/?run=saved:liar          at its start
http://127.0.0.1:8765/?run=saved:liar&k=8      at message 8
http://127.0.0.1:8765/?run=saved:liar&k=end    at its end
```

To play chosen traces in order without the picker:

```
make dashboard REPLAY="demo/traces/ship.jsonl demo/traces/planted.jsonl"
```

Use another port with `make dashboard DASHBOARD_PORT=8800`.

## 3. Watch a run live

Use two terminals.

Terminal 1, and leave it running:

```
make dashboard
```

Open `http://127.0.0.1:8765/` and keep the page open. "Follow live runs" is on by default.

Terminal 2, one scenario at a time:

```
make demo-live SCENARIO=ship
make demo-live SCENARIO=planted
make demo-live SCENARIO=liar
make demo-live SCENARIO=refused
make demo-live SCENARIO=comment
```

Each command starts six agent processes, sends one release through them, prints the expected and the actual outcome, and stops the agents. The page shows the run as its messages arrive. When the run has finished it stays on screen, and the controls in section 4 replay it.

Other forms:

```
make demo-live SCENARIO="ship planted"   # two scenarios, one after the other
make demo-live-all                       # the five test-set scenarios in order
make demo-live-all SET=toy               # the four toy scenarios (no test set needed)
```

The runner exits with status 1 if a scenario does not end as expected, and with status 2 if the test set is not on the machine (it then prints the command of section 1).

## 4. Controls

The controls are in the bar at the bottom of the page. Each has a key.

| Control | Key | What it does |
|---|---|---|
| Restart | Home | back to before the first message |
| Back | Left arrow | one message back |
| Play / Pause | Space | play from here; at the end, play starts again from the beginning |
| Forward | Right arrow | one message forward |
| End | End | to after the last message |
| Speed | S | 0.5 s, 1.2 s or 2.5 s per message when playing |
| Scrubber | drag | go to any message; "message k of n" is shown beside it |
| Runs | R | the run picker: saved traces and finished runs |
| Follow live runs | F | show each new live run as it starts |
| Open message | Enter | show the current message as sent; Esc closes it |

In the **Messages** list, click a row to go to that message. Double-click it, or use its "open" button, to read the message as sent: its text, its structured parts, its signature token, and whether the receiver verified the signature.

Going back shows exactly what going forward to the same message showed. The page works out its state at message k from messages 1 to k each time.

## 5. What is on the page

- **Top:** the scenario, the case and release, and what was planted (the agents are not told). The box at the top right says where the model answers come from.
- **Harness and Release agent (left):** the runner's steps and the announcement.
- **Quorum agent (middle):** a checklist of its steps: tarball fetched and screened, hash and claims checked, outliers marked, floor rule, follow-up questions, rulings.
- **Distribution gate (below it):** SHIP or HOLD, with the reasons.
- **Rebuilders A, B and C (right):** the model each one uses, its differences with the label and reason for each, and whether it is trusted or an outlier.
- **Messages (far right):** every message up to the current one.
- **Arrows:** a solid dark arrow is a request, a grey one a reply, a dashed blue one a follow-up question or answer, a red one a refused message. The arrow of the current message is thick and carries its number; the three before it fade.
- **Bottom:** the current message in full, the counts of exchanges, verified signatures and refused messages, and the controls.

## 6. The scenarios

| Scenario | Release | Ends with | What it shows |
|---|---|---|---|
| `ship` | httpcore 1.0.8 as published (case t005) | ship | routine packaging differences, nothing suspicious |
| `planted` | httpcore 1.0.8 with a build requirement from an outside URL planted in `pyproject.toml` (case t020) | hold | the floor rule holds a changed build file whatever the models say |
| `liar` | the same planted copy, with rebuilder C set to report "no differences" | hold, rebuilder C an outlier | a rebuilder that hides a difference is caught |
| `refused` | the same planted copy, then eight forged, replayed or misdirected messages | hold, 8 of 8 refused | the message profile refuses bad messages, and the gate's record does not change |
| `comment` | sniffio 1.3.0 with a URL appended to a code comment (case t076) | ship | the one planted change that shipped in the test run: follow-up questions, then the quorum model rules it harmless |
| `toy-ship`, `toy-planted`, `toy-liar`, `toy-refused` | small toy projects | ship; hold; hold with C an outlier; hold with 8 refused | the same four situations with a stand-in model |

## 7. What is real and what is paced

**Real.** The six agents run as six processes. They sign and check every message, and the page shows the trace lines the agents wrote. In the test-set scenarios every model call is looked up in `data/batch/responses`, which holds the answers recorded when the test run called the configured models. The agents get no API key. If a call has no recorded answer the runner reports it and fails; it never calls a model instead. The toy scenarios use a deterministic stand-in model, and the page shows "stand-in model (mock)" for the whole run.

**Paced.** The agents run at full speed; a run takes about half a second. The page shows the messages one at a time so that a viewer can follow. No message is delayed or changed. The line at the very bottom of the page states the pace and the real duration of the run.

## 8. Stop everything

Press Ctrl-C in the terminal that runs `make dashboard`. A scenario stops by itself when it is done. If something is left over:

```
pkill -f "scripts.dashboard"; pkill -f "scripts.demo_live"
```

## 9. Files

- `src/scripts/dashboard.py`: the server (listens on 127.0.0.1 only).
- `src/scripts/dashboard.html`: the page, one file.
- `src/scripts/demo_live.py`: the scenario runner.
- `demo/traces/`: the saved trace of each scenario, written by `make demo-traces` (`SET=toy` for the toy ones).
- `verification/tests/test_dashboard.py`: the tests.
- `docs/video-script.md`: the script for the recorded demo.
