# Host tests for the portable core: `make test`
CC      ?= cc
CFLAGS  := -std=c99 -Wall -Wextra -Werror -O1 -g -fsanitize=address,undefined
SRC     := $(wildcard *.c)
TESTS   := $(patsubst test/%.c,build/%,$(wildcard test/test_*.c))

test: $(TESTS)
	@fail=0; for t in $(TESTS); do echo "== $$t"; ./$$t || fail=1; done; exit $$fail

build/%: test/%.c $(SRC) $(wildcard *.h) test/t.h
	@mkdir -p build
	$(CC) $(CFLAGS) -o $@ $< $(SRC)

clean:
	rm -rf build
.PHONY: test clean
