#pragma once
#include "prefetch.hpp"
#include "../statistics/schedule_report.hpp"

namespace ntt {
// Workload harness, lines 157-274. Readiness and the abstract twiddle
// buffer retain the document's stub semantics, even on explicit memory.
template <class Base, bool Reporting> class GlobalPrefetchSchedule : public Base {
    const Policy &p;
    ScheduleReport *report;
    static bool prefetch_ready(unsigned) { return true; }
    static void wait_ready(unsigned) {}
    static bool tw_cached(unsigned) { return true; }

    void prefetch_operand_pair(StepDesc from, StepDesc sd) {
        unsigned lo = 2 * sd.half() * sd.block;
        this->hint(from, sd, Object::coeff, lo);
        this->hint(from, sd, Object::coeff, lo + sd.half());
    }
    void prefetch_twiddle(StepDesc from, StepDesc sd, unsigned jv) {
        unsigned k = sd.half() + jv * p.V;
        this->hint(from, sd, Object::root, k);
        this->hint(from, sd, Object::shoup, k);
    }
    void prefetch_stage_twiddle(StepDesc from, StepDesc sd) { prefetch_twiddle(from, sd, 0); }

    template <class Phase> void issue_one(StepDesc from, StepDesc sd, bool initial) {
        prefetch_operand_pair(from, sd);
        if constexpr (std::is_same_v<Phase, PhaseA>) {
            if (sd.block == 0)
                prefetch_stage_twiddle(from, sd);
        } else if (!tw_cached(sd.stage) && sd.block == 0) {
            for (unsigned jv = 0; jv < sd.half() / p.V; ++jv)
                prefetch_twiddle(from, sd, jv);
        }
        if constexpr (Reporting)
            report->issue(from, sd, initial, std::is_same_v<Phase, PhaseA> && sd.block == 0);
    }
    void issue(StepDesc from, StepDesc target, bool initial) {
        if (target.half() <= p.V)
            issue_one<PhaseA>(from, target, initial);
        else
            issue_one<PhaseB>(from, target, initial);
    }

public:
    GlobalPrefetchSchedule(const Policy &policy, Base base, ScheduleReport *observer)
        : Base(std::move(base)), p(policy), report(observer) {}
    void prologue() {
        if constexpr (Reporting)
            report->prologue();
        for (unsigned i = 0; i < std::min(p.D, kSteps.count()); ++i)
            issue(kSteps[0], kSteps[i], true);
    }
    void step(StepDesc sd) {
        unsigned i = sd.i();
        if (p.D < kSteps.count() - i)
            issue(sd, kSteps[i + p.D], false);
        bool ready = prefetch_ready(i);
        if constexpr (Reporting)
            report->ready(sd, ready);
        if (!ready)
            wait_ready(i);
        if constexpr (Reporting)
            report->exec(sd);
    }
    void store(Chunk c) {
        Base::store(c);
        if constexpr (Reporting) {
            // CPU trace chunks are scalar. Count only complete vector groups.
            unsigned end = c.j + c.count;
            if (end == c.step.half() || end % p.V == 0)
                report->butterfly(c.step, c.step.half() > p.V && tw_cached(c.step.stage));
            if (end == c.step.half())
                report->store_pair(c.step);
        }
    }
    void epilogue() {
        if constexpr (Reporting)
            report->epilogue();
    }
};
} // namespace ntt
