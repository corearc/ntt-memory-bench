CXX ?= c++
CXXFLAGS ?= -O3 -g -Wall -Wextra
LOG_N ?= 16
BIN = build/harness/ntt-$(LOG_N)

.PHONY: all test check
all: $(BIN)

$(BIN): src/main.cpp $(wildcard src/*.hpp src/*/*.hpp) Makefile
	mkdir -p build/harness
	$(CXX) $(CXXFLAGS) -std=c++17 -DLOG_POINTS=$(LOG_N) src/main.cpp -o $@

check:
	python3 run.py prefetch_v1 --check

test:
	python3 -m unittest discover -s tests -v
