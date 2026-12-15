#pragma once
#include "baseline.hpp"
namespace ntt {
template <class Base> class PrefetchSchedule : public Base {
    const Policy &p;
    bool active = false;
    unsigned next = 0, end = 0;

    // Unlike global prefetch, the selected table entries are requested
    // even in Phase B, independently of the harness twiddle-buffer stub.
    void issue(StepDesc from, StepDesc sd) {
        if (p.operands)
            prefetch_operand_pair(*this, from, sd);
        if (sd.block == 0 && (p.root || p.shoup))
            for (unsigned j = 0; j < sd.half(); j += p.V)
                prefetch_twiddle(*this, from, sd, j, p.root, p.shoup);
    }

public:
    PrefetchSchedule(const Policy &policy, Base base) : Base(std::move(base)), p(policy) {}
    void begin_stage(unsigned s) {
        Base::begin_stage(s);
        active = s >= p.first && s <= p.last;
        if (active && (!p.cross || s == p.first))
            fill_window(s, p.cross ? p.last : s);
    }
    void fill_window(unsigned first, unsigned last) {
        const StepDesc start{first, 0};
        const unsigned begin = start.i(N);
        end = last == LOGN ? kSteps.count() : N - (N >> last);
        next = begin;
        if (!p.D) {
            next = end;
            return;
        }
        while (next < end && next < begin + p.D) {
            issue(start, kSteps[next]);
            next += p.interval;
        }
    }
    void step(StepDesc sd) {
        Base::step(sd);
        if (active && next < end && next == sd.i(N) + p.D) {
            issue(sd, kSteps[next]);
            next += p.interval;
        }
    }
};
} // namespace ntt
