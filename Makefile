# Rebuild Quorum. See README.md. Later phases add targets below.
PYTHON ?= python3
VENV := .venv
PY := $(VENV)/bin/python
export PYTHONPATH := src

.PHONY: setup test demo eval-mock eval-replay eval-live verify clean testset \
        fetch-real testset-real eval-mock-real eval-mock-real-heldout \
        eval-mock-real-heldout2 batch-selftest eval-batch keys auth-check \
        fetch-dev2 testset-dev2 fetch-heldout3 testset-heldout3 eval-mock-real-heldout3 \
        dashboard demo-live demo-live-all demo-traces

setup: $(VENV)/.installed
	$(MAKE) testset

$(VENV)/.installed: requirements.txt
	$(PYTHON) -m venv $(VENV)
	$(PY) -m pip install -q --upgrade pip
	$(PY) -m pip install -q -r requirements.txt
	touch $@

# Make sure output/artifacts/ matches data/cases.jsonl (regenerates it if not). It never
# installs anything; run `make setup` first on a fresh clone.
testset:
	$(PY) -m testset.generate_cases --ensure

test: testset
	$(PY) -m pytest verification/tests

# Full matrix in mock mode. Mock numbers are not evaluation results: they go to output/mock/
# (the real sets to output/mock-real*/, all git-ignored) and never to output/results/, which is reserved for the real run.
eval-mock:
	$(PY) -m eval.run_eval --mode mock --config configs/eval.yaml --out output/mock/

# The real test set (data/real/README.md). fetch-real needs the network: it clones the pinned
# GitHub repositories, downloads the pinned release tarballs and the pinned autotools packages
# of data/real/toolchains.yaml, verifies every commit and sha256 and unpacks the toolchains,
# executing nothing; then it derives the case artifacts, as testset-real does. The other three
# targets work offline afterwards. Deriving rebuilds each release: where a toolchain is
# unpacked and GNU m4, perl and a sandbox are found, the rebuild of an autotools release runs
# that toolchain's `autoreconf -fi` on the pinned git checkout in the sandbox (D-043);
# RQ_REGENERATE=0 switches that off and rebuilds tracked files only, as before.
fetch-real:
	$(PY) -m testset.fetch_real

testset-real:
	$(PY) -m testset.real_cases --ensure
	$(PY) -m testset.real_cases --ensure --heldout
	$(PY) -m testset.real_cases --ensure --heldout2

eval-mock-real: testset-real
	$(PY) -m eval.run_eval --mode mock --config configs/eval-real.yaml --out output/mock-real/

# The held-out set (data/real/README.md).
eval-mock-real-heldout: testset-real
	$(PY) -m eval.run_eval --mode mock --config configs/eval-real-heldout.yaml --out output/mock-real-heldout/

# The second held-out set (D-054).
eval-mock-real-heldout2: testset-real
	$(PY) -m eval.run_eval --mode mock --config configs/eval-real-heldout2.yaml --out output/mock-real-heldout2/

# The two sets of the selection rule (data/real/selection/RULE.md, D-057), each fetched and built
# only by its own targets: fetch-real, testset-real and test never touch them. dev2 is development
# data (genuine releases only, compared with no model). heldout3 is the test: it is fetched,
# built and compared only on purpose, after the code is frozen and tagged; its ensure step stops
# with a message, and fetches nothing, when the set is not fetched.
fetch-dev2:
	$(PY) -m testset.fetch_real --dev2

testset-dev2:
	$(PY) -m testset.real_cases --ensure --dev2

fetch-heldout3:
	$(PY) -m testset.fetch_real --heldout3

testset-heldout3:
	$(PY) -m testset.real_cases --ensure --heldout3

eval-mock-real-heldout3: testset-heldout3
	$(PY) -m eval.run_eval --mode mock --config configs/eval-real-heldout3.yaml --out output/mock-real-heldout3/

# Full matrix from the recorded responses in data/replay/; no network, no API keys.
eval-replay:
	$(PY) -m eval.run_eval --mode replay --config configs/eval.yaml --out output/

# Full matrix with live model calls, recording every response under data/replay/.
# The harness refuses to start unless a human has already set RQ_ALLOW_LIVE=1;
# nothing in this Makefile or the harness sets it.
eval-live:
	$(PY) -m eval.run_eval --mode record --config configs/eval.yaml --out output/

# The batch path (D-045, D-046): every model call goes through the providers' batch
# interfaces at the batch price, with prompt caching for prompts that repeat
# (src/eval/run_batch.py).
#
# batch-selftest is free and offline: the deterministic stand-in answers through the batch
# path (waiting prompts, jobs, waves, recorded answers), and the decisions must equal those of
# a plain mock run of the same cases. BATCH_SELFTEST_LIMIT cases per variant (empty = all).
BATCH_SELFTEST_LIMIT ?= 3
batch-selftest: testset
	rm -rf output/batch-selftest
	$(PY) -m eval.run_eval --mode mock --config configs/eval.yaml --out output/batch-selftest/mock/ $(if $(BATCH_SELFTEST_LIMIT),--limit $(BATCH_SELFTEST_LIMIT))
	$(PY) -m eval.run_batch --provider fake --config configs/eval.yaml --out output/batch-selftest/batch/ $(if $(BATCH_SELFTEST_LIMIT),--limit $(BATCH_SELFTEST_LIMIT))
	$(PY) verification/compare_runs.py output/batch-selftest/mock/runs.jsonl output/batch-selftest/batch/runs.jsonl

# Paid. The target contacts the providers only when a human has already set RQ_ALLOW_LIVE=1
# and RQ_MAX_USD (the spending cap in USD); nothing in this Makefile or the harness sets
# them. Without RQ_ALLOW_LIVE it only replays the answers recorded under data/batch/, which
# needs no network and no key: that is how a batch run is reproduced. Needs
# requirements-live.txt (the Docker image has it: `make docker-eval-batch`).
#
# eval-batch: the matrix of BATCH_CONFIG into BATCH_OUT. The default is the one reported set,
# the test set: configs/eval-real-heldout3.yaml into output/results/test-set. The two earlier
# sets, the development set and the well-known set, were used to build the system and are not
# reported; their recorded answers replay into a folder of the caller's choice, for example
# under output/runs/, which is git-ignored (in the container: make docker-run DOCKER_CMD="...")
#   make eval-batch BATCH_CONFIG=configs/eval-real.yaml BATCH_OUT=output/runs/development-set
#   make eval-batch BATCH_CONFIG=configs/eval-real-heldout2.yaml BATCH_OUT=output/runs/well-known-set
# BATCH_SERIES names a repetition (another series makes every call again) and BATCH_ARGS passes
# further options, for example
#   make eval-batch BATCH_SERIES=rep2 BATCH_OUT=output/results/test-set-rep2 BATCH_ARGS="--only TS1-floor-on,TS1-floor-off,TS2"
# A run reuses the answers recorded for the same calls under the same series, so they are paid once.
BATCH_CONFIG ?= configs/eval-real-heldout3.yaml
BATCH_OUT ?= output/results/test-set
BATCH_SERIES ?=
BATCH_ARGS ?=

eval-batch:
	$(PY) -m eval.run_batch --config $(BATCH_CONFIG) --out $(BATCH_OUT)/ --series "$(BATCH_SERIES)" $(BATCH_ARGS)

# Three releases end to end with a readable trail of the NLIP messages: a harmless one
# ships, a malicious one is held, and a malicious one is held with a lying rebuilder exposed.
# Mock mode in Stage A (no API keys needed); replay mode once recorded responses exist.
DEMO_MODE ?= mock
demo: testset
	$(PY) -m scripts.demo --mode $(DEMO_MODE)

# A key set for the agents and the harness in output/keys/ (git-ignored), where the agents look
# when RQ_KEY_DIR is not set (D-050). It refuses to replace an existing set; LocalCluster, the
# tests, the demo and the evaluation make their own and do not need this.
keys:
	$(PY) -m scripts.keys init --dir output/keys

# Forged, replayed and misdirected messages against the six agents: every attempt must be
# refused and the gate's record left unchanged (D-050). Mock mode, a new key set, no model call.
auth-check: testset
	$(PY) -m scripts.auth_check

# The live demo dashboard (demo/README.md). `make dashboard` serves the page on
# 127.0.0.1:$(DASHBOARD_PORT) and shows every run that `make demo-live` starts after it;
# `make dashboard REPLAY="demo/traces/toy-ship.jsonl ..."` plays saved traces instead.
# `make demo-live SCENARIO=ship` runs one scenario (several: SCENARIO="ship planted") in a new
# six-agent cluster and exits non-zero if it does not end as expected. The real scenarios use
# the test set (make fetch-heldout3 testset-heldout3, network once) and the answers recorded in
# the test run; the toy-* ones the stand-in model. No model is called by any of them.
DASHBOARD_PORT ?= 8765
REPLAY ?=
SCENARIO ?= ship
SET ?= real
DEMO_DELAY ?= 2
dashboard:
	$(PY) -m scripts.dashboard --port $(DASHBOARD_PORT) $(if $(strip $(REPLAY)),--replay-trace $(REPLAY),)

demo-live:
	$(PY) -m scripts.demo_live --start-delay $(DEMO_DELAY) $(foreach s,$(SCENARIO),--scenario $(s))

demo-live-all:
	$(PY) -m scripts.demo_live --all --set $(SET) --start-delay $(DEMO_DELAY)

# The saved traces in demo/traces/, written by the runner (never by hand): make demo-traces SET=toy
demo-traces:
	$(PY) -m scripts.demo_live --all --set $(SET) --start-delay 0 --save-trace demo/traces

# Tests, then the clean-clone reproduction check.
VERIFY_MODE ?= mock
verify: test
	verification/clean_clone.sh $(VERIFY_MODE)

clean:
	rm -rf output/artifacts output/runs output/logs output/mock output/mock-real* output/batch-selftest .pytest_cache
	find . -name __pycache__ -not -path './.venv/*' -prune -exec rm -rf {} +

# ---------------------------------------------------------------- Docker
# The same targets inside the project's image (Dockerfile, docker-compose.yml), which is the
# reference environment: `make docker-<target>` runs `make <target>` in the `runner` service,
# on this checkout (bind-mounted, so results land here) and as the calling user. The test sets
# and the unpacked toolchains live in the named volume rq-artifacts, never in this checkout's
# output/artifacts. Nothing here needs `make setup`: the image has the packages.
#
# These targets cannot call a model: the runner service gets no API key and no RQ_ALLOW_LIVE.
# The run with the configured models uses the runner-live service, which a human starts by
# name (see the top of docker-compose.yml).
.PHONY: docker-build docker-run docker-shell docker-sandbox docker-test docker-testset \
        docker-fetch-real docker-testset-real docker-eval-mock docker-eval-mock-real \
        docker-eval-mock-real-heldout docker-eval-mock-real-heldout2 docker-demo docker-verify \
        docker-batch-selftest docker-auth-check docker-eval-batch \
        docker-up docker-case docker-down \
        docker-fetch-dev2 docker-testset-dev2 docker-fetch-heldout3 docker-testset-heldout3 \
        docker-eval-mock-real-heldout3

# --env-file /dev/null: compose does not open .env for these targets.
DOCKER_COMPOSE := docker compose --env-file /dev/null
# output/artifacts is created here first: Docker would otherwise create the volume's mount
# point in the checkout as root. -T: no terminal in the container, so output is the same
# whether or not make runs in one (docker-shell is the exception).
DOCKER_AS_ME = mkdir -p output/artifacts && RQ_UID=$$(id -u) RQ_GID=$$(id -g) $(DOCKER_COMPOSE) run --rm
DOCKER_RUN = $(DOCKER_AS_ME) -T runner

docker-build:
	$(DOCKER_COMPOSE) build

# Any command in the container: make docker-run DOCKER_CMD="python -m eval.metrics --help"
DOCKER_CMD ?= make test
docker-run:
	$(DOCKER_RUN) $(DOCKER_CMD)

docker-shell:
	$(DOCKER_AS_ME) runner bash

# What the autoreconf recipe finds in the container: GNU m4, perl, the sandbox, the toolchains.
docker-sandbox:
	$(DOCKER_RUN) python -m rebuild.autoreconf

docker-test docker-testset docker-fetch-real docker-testset-real docker-eval-mock \
docker-eval-mock-real docker-eval-mock-real-heldout docker-eval-mock-real-heldout2 \
docker-demo docker-verify \
docker-batch-selftest docker-auth-check \
docker-fetch-dev2 docker-testset-dev2 docker-fetch-heldout3 docker-testset-heldout3 \
docker-eval-mock-real-heldout3:
	$(DOCKER_RUN) make $(patsubst docker-%,%,$@)

# The run with the configured models, through the providers' batch interfaces (see
# eval-batch above), in the runner-live service: the only service that gets the API keys,
# which compose loads from .env into that container alone. A person starts it, with the live
# switch RQ_ALLOW_LIVE and the spending cap RQ_MAX_USD set in the shell that runs make; a
# value for either in .env is not used. Without the switch this target only replays the
# answers recorded under data/batch/ (no network, no key), which is how a run is reproduced.
# Waiting prompts, job state and recorded answers are in data/batch/ in this checkout, so a
# stopped run goes on where it was when the same target is started again.
DOCKER_LIVE = $(DOCKER_AS_ME) -T runner-live
docker-eval-batch:
	$(DOCKER_LIVE) make $(patsubst docker-%,%,$@) BATCH_CONFIG="$(BATCH_CONFIG)" BATCH_OUT="$(BATCH_OUT)" BATCH_SERIES="$(BATCH_SERIES)" BATCH_ARGS="$(BATCH_ARGS)"

# The six agents as six services, and one case through them (mock mode):
#   make docker-up && make docker-case CASE=c059 && make docker-down
CASE ?= c059
docker-up:
	$(DOCKER_COMPOSE) up -d --build --wait

docker-case:
	CASE=$(CASE) $(DOCKER_COMPOSE) --profile tools run --rm tools

docker-down:
	$(DOCKER_COMPOSE) down
