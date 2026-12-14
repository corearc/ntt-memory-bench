#pragma once
#include "baseline.hpp"
#include <type_traits>
namespace ntt {
struct PhaseA {};
struct PhaseB {};
template <class Base> class PrefetchSchedule : public Base {
    const Policy &p;
    bool active = false;
    unsigned next = 0, end = 0;

    void prefetch_operand_pair(StepDesc from, StepDesc sd) {
        unsigned half = sd.half(), lo = 2 * half * sd.block;
        this->hint(from, sd, Object::coeff, lo);
        this->hint(from, sd, Object::coeff, lo + half);
    }
    void prefetch_twiddle(StepDesc from, StepDesc sd, unsigned j) {
        unsigned k = sd.half() + j;
        if (p.root)
            this->hint(from, sd, Object::root, k);
        if (p.shoup)
            this->hint(from, sd, Object::shoup, k);
    }
    template <class Phase> void issue_one(StepDesc from, StepDesc sd) {
        if (p.operands)
            prefetch_operand_pair(from, sd);
        if (sd.block != 0 || !(p.root || p.shoup))
            return;
        if constexpr (std::is_same_v<Phase, PhaseA>) {
            prefetch_twiddle(from, sd, 0);
        } else {
            for (unsigned j = 0; j < sd.half(); j += p.V)
                prefetch_twiddle(from, sd, j);
        }
    }
    void issue(StepDesc from, StepDesc sd) {
        if (sd.half() <= p.V)
            issue_one<PhaseA>(from, sd);
        else
            issue_one<PhaseB>(from, sd);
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
        const unsigned begin = start.i();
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
        if (active && next < end && next == sd.i() + p.D) {
            issue(sd, kSteps[next]);
            next += p.interval;
        }
    }
};
} // namespace ntt
