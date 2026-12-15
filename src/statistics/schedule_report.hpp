#pragma once
#include "../config.hpp"
#include <fstream>

namespace ntt {
// The harness counts calls on pairs and subvectors, independent of the
// number of CPU addresses or HBM transfers that implement those calls.
class ScheduleReport {
    struct Counters {
        Word steps = 0, issued = 0, prologue = 0, cross = 0, stage_tw = 0;
        Word checks = 0, stalls = 0, loads = 0, stores = 0, butterflies = 0, tw_loads = 0,
             hit_buf = 0;
    };
    std::array<Counters, LOGN> stats{};
    Counters previous{};
    std::ofstream stages, events;
    Word id = 0, serial = 0, limit;
    unsigned V;

    void event(const char *op, StepDesc from, StepDesc target, bool tw = false,
               bool initial = false) {
        if (serial >= limit)
            return;
        events << serial++ << ',' << id << ',' << op << ',' << from.i(N) << ',' << from.stage << ','
               << from.block << ',' << target.i(N) << ',' << target.stage << ',' << target.block
               << ',' << (target.half() <= V ? "A" : "B") << ',' << tw << ',' << initial << '\n';
    }

public:
    ScheduleReport(bool enabled, Word trace_limit, unsigned width) : limit(trace_limit), V(width) {
        if (!enabled)
            return;
        stages.exceptions(std::ios::failbit | std::ios::badbit);
        stages.open("schedule_stages.csv");
        stages << "ntt,stage,phase,steps,prefetch_issued,prologue_issued,cross_stage_issued,"
                  "prefetch_stage_twiddle,ready_checks,prefetch_stalls,data_loads,data_stores,"
                  "butterflies,tw_loads,tw_loads_hit_buf\n";
        if (!limit)
            return;
        events.exceptions(std::ios::failbit | std::ios::badbit);
        events.open("schedule_events.csv");
        events << "event,ntt,op,step,stage,block,target_step,target_stage,target_block,target_"
                  "phase,prefetch_stage_twiddle,in_prologue\n";
    }
    void prologue() { event("PROLOGUE", kSteps[0], kSteps[0]); }
    void issue(StepDesc from, StepDesc target, bool initial, bool tw) {
        auto &c = stats[target.stage - 1];
        ++c.issued;
        c.prologue += initial;
        c.cross += from.stage != target.stage;
        c.stage_tw += tw;
        event("ISSUE", from, target, tw, initial);
    }
    void ready(StepDesc sd, bool ready) {
        auto &c = stats[sd.stage - 1];
        ++c.checks;
        c.stalls += !ready;
        event(ready ? "READY" : "WAIT", sd, sd);
    }
    void exec(StepDesc sd) {
        auto &c = stats[sd.stage - 1];
        ++c.steps;
        event("EXEC", sd, sd);
    }

    // Execution counts come from the shared kernel. ISSUE is attributed to
    // its target stage, so that count cannot use the issuing stage's delta.
    template <class KernelCounters> void end_stage(unsigned stage, const KernelCounters &total) {
        auto &c = stats[stage - 1];
        c.loads = total.data_loads - previous.loads;
        c.stores = total.data_stores - previous.stores;
        c.butterflies = total.butterflies - previous.butterflies;
        c.tw_loads = total.tw_loads - previous.tw_loads;
        c.hit_buf = total.tw_loads_hit_buf - previous.hit_buf;
        previous.loads = total.data_loads;
        previous.stores = total.data_stores;
        previous.butterflies = total.butterflies;
        previous.tw_loads = total.tw_loads;
        previous.hit_buf = total.tw_loads_hit_buf;
    }
    template <class KernelCounters> void epilogue(const KernelCounters &total) {
        if (total.prefetch_issued != kSteps.count() || total.prefetch_stalls)
            throw std::logic_error("global prefetch counters disagree");
        previous = {};
        auto last = kSteps[kSteps.count() - 1];
        event("EPILOGUE", last, last);
        for (unsigned s = 1; s <= LOGN; ++s) {
            auto &c = stats[s - 1];
            if (c.steps != kSteps.count(s) || c.issued != c.steps || c.checks != c.steps ||
                c.loads != 2 * c.steps || c.stores != 2 * c.steps)
                throw std::logic_error("incomplete global prefetch schedule");
            stages << id << ',' << s << ',' << (StepDesc{s, 0}.half() <= V ? "A" : "B") << ','
                   << c.steps << ',' << c.issued << ',' << c.prologue << ',' << c.cross << ','
                   << c.stage_tw << ',' << c.checks << ',' << c.stalls << ',' << c.loads << ','
                   << c.stores << ',' << c.butterflies << ',' << c.tw_loads << ',' << c.hit_buf
                   << '\n';
            c = {};
        }
        ++id;
    }
    void close() {
        if (stages.is_open())
            stages.close();
        if (events.is_open())
            events.close();
    }
};
} // namespace ntt
