# NTT workload

Use Make and a C++17 compiler (Clang or GCC) on x86-64. On Apple Silicon the Makefile builds an x86-64 executable for Rosetta.

```sh
cd workload
make
./study timing
./study report

make study-65536
./study-65536 timing
./study-65536 report

make test
```

The default build uses N=1024, V=64, D=4 and REPS=100. Each run processes one limb. The original LIMBS constant does not add a loop. Repetitions reuse the same in-place array. Each call interprets its input as bit-reversed and writes natural-order output.

The default kernel stores each twiddle as `w * 2^64 mod q` in a single table. Montgomery multiplication leaves coefficients in ordinary representation throughout the transform. For Shoup comparisons, run `python3 run.py --layout soa` or `python3 run.py --layout aos` from the repository root.

`workload.hpp` contains the generic harness. `ntt_kernel.hpp` supplies the 64-bit negacyclic DIT kernel. To use an existing harness, place both `ntt_kernel.hpp` and `memory_primitives.hpp` beside the matching `workload.hpp` and call `Workload<NttKernel, Mode::Timing>::run()` or `Workload<NttKernel, Mode::Report>::run()`.

The step count is per transform. Counters and timings accumulate over all repetitions. Total timing includes prologue and epilogue. Stage timing sums the execution part of each step. The original `rdtsc` reads are unserialized. Treat the values as timestamp deltas, especially under emulation.

Each block counts two operand loads and two stores. Butterfly counts refer to vector groups. Prefetches use CPU hints. The original always-ready and twiddle-buffer assumptions remain in effect, so stall and buffer counters cannot establish hardware latency or cache hits.
