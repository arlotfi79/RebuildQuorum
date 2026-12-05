# One image for everything: the six agents, the tests, the evaluations and the tools.
#
#   docker compose build            # or: make docker-build
#   make docker-test                # the test suite inside the container
#
# Pinned so that a rebuild next month gives the same environment:
# - the base image by digest (an image index, so linux/arm64 and linux/amd64 both resolve);
# - Debian packages from snapshot.debian.org at the snapshot the base image itself was built
#   from (its /etc/apt/sources.list.d/debian.sources names that snapshot in a comment);
# - Python packages by exact version in requirements.txt and requirements-live.txt.
FROM python:3.14.7-slim-trixie@sha256:51dafde81dbdb6ebde285137a295cf18a47ca95234fe388a343719cb97305b3d

ARG DEBIAN_SNAPSHOT=20260918T000000Z

# git, make: the rebuilds and the Makefile. m4, perl: what the pinned autotools of
# data/real/toolchains.yaml run with (D-043). bubblewrap: the sandbox they run in on Linux.
# curl: the compose health checks. ca-certificates: https for `make fetch-real`.
# procps: `ps` and `pgrep`, which the tests use to check that a stopped cluster left no process.
RUN set -eux; \
    sed -i \
        -e "s|http://deb.debian.org/debian-security|http://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}|" \
        -e "s|http://deb.debian.org/debian|http://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}|" \
        /etc/apt/sources.list.d/debian.sources; \
    apt-get -o Acquire::Check-Valid-Until=false -o Acquire::Retries=5 update; \
    apt-get install -y --no-install-recommends \
        bubblewrap ca-certificates curl git m4 make perl procps; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt requirements-live.txt ./
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt -r requirements-live.txt

COPY . /app

# The `runner` service bind-mounts the checkout over /app and runs as the host's user, so:
# - git must accept a directory that belongs to another user (it refuses one otherwise);
# - the named volumes over output/ and output/artifacts must be writable by any user. A new
#   named volume takes its mode from the image's directory at the mount point.
RUN git config --system --add safe.directory '*' \
 && mkdir -p /app/output/artifacts \
 && chmod 1777 /app/output /app/output/artifacts

# PY: the Makefile's targets use $(PY), which defaults to the virtualenv of `make setup`
# (.venv/bin/python). The image has the packages installed for its own interpreter, and a
# bind-mounted checkout may carry a virtualenv built for another system, so every `make` in the
# container is told to use the image's interpreter. MAKEFLAGS is how make takes such a setting
# from the environment with the force of a command-line argument.
# RQ_LLM_MODE=mock: nothing in the image calls a model. Live and record mode need
# RQ_ALLOW_LIVE=1 from a human at run time and the keys from the environment; neither is ever
# written into the image (see the runner-live service in docker-compose.yml).
ENV PYTHONPATH=src \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MAKEFLAGS="PY=python" \
    RQ_LLM_MODE=mock

# Each service overrides this with its own command (see docker-compose.yml).
CMD ["uvicorn", "agents.release.main:app", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8001"]
