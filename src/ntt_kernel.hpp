#pragma once
#include "steps.hpp"

namespace ntt {
struct Chunk {
    StepDesc step;
    unsigned j, count, lo, hi, tw;
};
struct Operands {
    Word *x, *y;
    const Word *w, *ratio;
};

// The only forward DIT traversal. Neither the math nor the indices depend on
// storage. The schedule keeps the operand views live until store() returns.
struct NttKernel {
    template <class Schedule>
    static void run(Word q, unsigned width, Schedule &schedule, Stamps *stamps = nullptr) {
        if (stamps)
            (*stamps)[0] = Clock::now();
        for (unsigned s = 1; s <= LOGN; ++s) {
            schedule.begin_stage(s);
            if (s == 1)
                schedule.prologue();
            const unsigned half = StepDesc{s, 0}.half();
            const unsigned count = std::min(half, width);
            for (unsigned b = 0; b < kSteps.count(s); ++b) {
                StepDesc sd{s, b};
                schedule.step(sd);
                for (unsigned j = 0; j < half; j += count) {
                    unsigned lo = 2 * half * b + j;
                    Chunk c{sd, j, count, lo, lo + half, half + j};
                    auto data = schedule.load(c);
                    for (unsigned i = 0; i < count; ++i)
                        shoup_butterfly(data.x[i], data.y[i], data.w[i], data.ratio[i], q);
                    schedule.store(c);
                }
            }
            schedule.end_stage(s);
            if (stamps)
                (*stamps)[s] = Clock::now();
        }
        schedule.epilogue();
    }
};
} // namespace ntt
