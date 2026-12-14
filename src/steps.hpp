#pragma once
#include "config.hpp"

namespace ntt {
struct StepDesc {
    unsigned stage, block;
    constexpr unsigned half() const { return 1u << (stage - 1); }
    constexpr unsigned i() const { return N - (N >> (stage - 1)) + block; }
};

// Resolve a future step in the global block stream in registers instead of
// issuing an extra memory load from an N-1 entry descriptor table.
template <unsigned N, unsigned LOGN> struct StepStream {
    static_assert(N == (1u << LOGN));
    static constexpr unsigned count() { return N - 1; }
    static constexpr unsigned count(unsigned s) { return N >> s; }
    constexpr StepDesc operator[](unsigned i) const {
        // The largest remaining power of two identifies the stage:
        // stage = LOGN - floor(log2(N-1-i)), for 0 <= i < count().
        unsigned s = 1 + unsigned(__builtin_clz(N - 1 - i) - __builtin_clz(N / 2));
        return {s, i - (N - (N >> (s - 1)))};
    }
};

inline constexpr StepStream<N, LOGN> kSteps{};
static_assert(kSteps[0].stage == 1 && kSteps[N - 2].stage == LOGN);

} // namespace ntt
