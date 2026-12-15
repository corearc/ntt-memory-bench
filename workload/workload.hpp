// workload.hpp
#pragma once
#include <cstdint>
#include <cstdio>
#include <cstring>

enum class Mode { Timing, Report };

// ---- Kernel concept (duck-typed, enforced only by instantiation) ----
// A Kernel must provide:
//   struct Config;                // static constexpr config (N, V, D, ...)
//   struct Counters;              // POD, zero-initializable
//   static constexpr uint32_t steps(); // total compute steps (for progress/report)
//   static void prologue(Counters&);   // prefetch fill BEFORE main loop
//   static void step(uint32_t i, Counters&); // compute step i
//   static void epilogue(Counters&);   // drain, final stores
//   static void report(const Counters&); // human-readable dump (Report mode only)
//   static void signature(const Counters&); // one fixed-field line (Timing mode only)

struct NoStats {};  // default stats sink

// ---- Timing primitive ----
static inline uint64_t now_cycles() {
    uint32_t lo, hi;
    asm volatile("rdtsc" : "=a"(lo), "=d"(hi));
    return (uint64_t)hi << 32 | lo;
}

// ---- Progress / summary sink: compiled out in Timing mode ----
template <Mode M> struct Sink;
template <> struct Sink<Mode::Timing> {
    template <typename K>
    static inline void report(const typename K::Counters&, uint32_t) {}
};
template <> struct Sink<Mode::Report> {
    template <typename K>
    static inline void report(const typename K::Counters& c, uint32_t n) {
        std::printf("== %s: %u steps ==\n", K::name(), n);
        K::report(c);
    }
};

// ---- The harness ----
template <typename Kernel, Mode M>
struct Workload {
    using C = typename Kernel::Counters;
    static constexpr uint32_t REPS = Kernel::Config::REPS;

    static void run_one(C& c) {
        const uint64_t t0 = now_cycles();
        Kernel::prologue(c);
        const uint32_t n = Kernel::steps();
        for (uint32_t i = 0; i < n; ++i)
            Kernel::step(i, c);
        Kernel::epilogue(c);
        c.cycles_total += now_cycles() - t0;
    }

    static void run() {
        C c{};
        for (uint32_t r = 0; r < REPS; ++r)    // warmup + measurement
            run_one(c);
        if constexpr (M == Mode::Timing)
            Kernel::signature(c);             // one fixed line
        else
            Sink<M>::template report<Kernel>(c, Kernel::steps());
    }
};
