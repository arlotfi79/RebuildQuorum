# Makefile for shrotate
PREFIX ?= /usr/local
PYTHON ?= python3

all: gen

gen:
	$(PYTHON) tools/gen.py

check:
	sh tests/run_tests.sh

install:
	PREFIX="$(PREFIX)" sh ./install.sh

.PHONY: all gen check install
