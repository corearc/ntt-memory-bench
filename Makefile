CXX ?= c++
CXXFLAGS ?= -O3 -g -Wall -Wextra
LOG_N ?= 16
LAYOUT ?= single
BIN = build/harness/ntt-$(LOG_N)
ifeq ($(LAYOUT),aos)
BIN := $(BIN)-aos
LAYOUT_FLAGS = -DNTT_SHOUP -DNTT_TWIDDLE_AOS
else ifeq ($(LAYOUT),soa)
BIN := $(BIN)-soa
LAYOUT_FLAGS = -DNTT_SHOUP
else ifneq ($(LAYOUT),single)
$(error LAYOUT must be single, soa or aos)
endif
HEADERS = $(wildcard workload/*.hpp src/*.hpp src/*/*.hpp)
TARGET = $(shell $(CXX) -dumpmachine)

# On non-x86 targets import the original Mode, Sink and Workload verbatim.
# Only the incompatible x86 timer is supplied by the host instead.
ifeq ($(filter x86_64% i686%,$(TARGET)),)
HOST = build/harness/host_workload.hpp
HOST_FLAGS = -DNTT_HOST_HARNESS -Ibuild/harness
endif

.PHONY: all test check
all: $(BIN)

$(BIN): src/experiment.cpp $(HEADERS) $(HOST) Makefile
	mkdir -p build/harness
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(HOST_FLAGS) $(LAYOUT_FLAGS) -std=c++17 -DLOG_POINTS=$(LOG_N) $< -o $@

build/harness/host_workload.hpp: workload/workload.hpp src/host_clock.hpp Makefile
	mkdir -p build/harness
	@{ echo '#include "../../src/host_clock.hpp"'; sed '/^static inline uint64_t now_cycles()/,/^}/d' $<; } > $@

check:
	python3 run.py prefetch_v1 --check

test:
	python3 -m unittest discover -s tests -v
	$(MAKE) -C workload test
