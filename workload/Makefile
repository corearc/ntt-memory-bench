CXX ?= c++
CXXFLAGS ?= -O3 -Wall -Wextra
# workload.hpp uses the original x86 RDTSC. On Apple Silicon use Rosetta.
ifeq ($(shell uname -s),Darwin)
ARCH = -arch x86_64
endif
COMPILE = $(CXX) $(CPPFLAGS) $(CXXFLAGS) $(ARCH) -std=c++17
HEADERS = workload.hpp ntt_kernel.hpp memory_primitives.hpp

.PHONY: all test
all: study

study: main.cpp $(HEADERS)
	$(COMPILE) $< -o $@

study-65536: main.cpp $(HEADERS)
	$(COMPILE) -DNTT_65536 $< -o $@

test-1024: tests/test_ntt.cpp $(HEADERS)
	$(COMPILE) $< -o $@

test-65536: tests/test_ntt.cpp $(HEADERS)
	$(COMPILE) -DNTT_65536 $< -o $@

test: study study-65536 test-1024 test-65536
	./test-1024
	./test-65536
	sh tests/check_output.sh ./study 1024
	sh tests/check_output.sh ./study-65536 65536
