# Makefile for tinylib
CC      ?= cc
AR      ?= ar
PYTHON  ?= python3
CFLAGS  ?= -O2 -Wall -Wextra
PREFIX  ?= /usr/local
OBJS    = src/tinylib.o src/strutil.o src/hashmap.o

all: gen libtinylib.a

gen:
	$(PYTHON) tools/gen.py

libtinylib.a: $(OBJS)
	$(AR) rcs $@ $(OBJS)

%.o: %.c
	$(CC) $(CFLAGS) -Iinclude -c $< -o $@

check: libtinylib.a tests/test_main.c
	$(CC) $(CFLAGS) -Iinclude tests/test_main.c libtinylib.a -o tests/test_main
	tests/test_main

install: libtinylib.a
	mkdir -p "$(PREFIX)/lib" "$(PREFIX)/include"
	cp libtinylib.a "$(PREFIX)/lib/"
	cp include/*.h "$(PREFIX)/include/"

clean:
	rm -f $(OBJS) libtinylib.a tests/test_main

.PHONY: all gen check install clean
