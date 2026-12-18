#pragma once
#include "memory/direct.hpp"
#include "reference.hpp"
#include "schedule/prefetch.hpp"
#include "statistics/schedule_report.hpp"
#include <memory>

namespace ntt {
struct Transform {
    static constexpr uint32_t LOGN = ntt::LOGN, N = ntt::N, REPS = 1;
};

// Non-owning binding valid for one synchronous call of the original harness.
// The runtime parameters are constant throughout that transform.
template <class Schedule, bool Global, bool Reporting> struct ExperimentPrimitives {
    struct Binding {
        ExperimentPrimitives &memory;
    };
    static constexpr bool global_prefetch = Global;
    static constexpr bool trace = Global && Reporting;
    // --native measures the full batch. --stage-profile uses stage boundaries.
    // Neither inserts the standalone study's two timestamp reads per block.
    static constexpr bool time_steps = false;
    Schedule &schedule;
    const Limb &tables;
    unsigned V, D, width;
    Stamps *stamps;
    ScheduleReport *observer;

    void begin_stage(unsigned s) {
        if (s == 1 && stamps)
            (*stamps)[0] = Clock::now();
        schedule.begin_stage(s);
    }
    void end_stage(unsigned s) {
        schedule.end_stage(s);
        if (stamps)
            (*stamps)[s] = Clock::now();
    }
    void step(StepDesc sd) { schedule.step(sd); }
    void hint(StepDesc from, StepDesc target, Object obj, unsigned index) {
        schedule.hint(from, target, obj, index);
    }
    Operands load_pair(Chunk chunk) { return schedule.load(chunk); }
    void store_pair(Chunk chunk, Operands) { schedule.store(chunk); }
    bool prefetch_ready(unsigned) const { return true; }
    void wait_ready(unsigned) {}
    bool tw_cached(unsigned) const { return true; }
    ScheduleReport &report() { return *observer; }
};

inline void verify(const Poly &got, const Poly &expected, std::size_t id) {
    auto diff = std::mismatch(got.begin(), got.end(), expected.begin());
    if (diff.first != got.end())
        throw std::runtime_error("wrong NTT " + std::to_string(id) + " coefficient " +
                                 std::to_string(diff.first - got.begin()));
}

struct Rns {
    // Both functional models use this input stream, oracle and output check.
    template <class Execute> static void replay(const Config &cfg, Execute execute) {
        auto data = std::make_unique<Poly>(), ref = std::make_unique<Poly>();
        for (std::size_t id = 0; id < cfg.count() * cfg.replay_reps; ++id) {
            cfg.fill(*data, id % cfg.count());
            *ref = *data;
            reference(*ref, cfg.limb(id));
            execute(id, *data, cfg.limb(id));
            verify(*data, *ref, id);
        }
    }

    template <RunMode M>
    static void run_one(Poly &data, const Limb &limb, Version v, const Policy &p,
                        ExperimentSink<M> &sink, Stamps *stamps = nullptr,
                        ScheduleReport *schedule_report = nullptr) {
        MemoryModel<DirectMemory<M>> memory(data, limb, sink);
        // Keep the scalar source-order CPU trace. Native code may vectorize.
        unsigned width = M == RunMode::Report ? 1 : p.V;
        run_one<M == RunMode::Report>(Baseline{memory}, limb, width, v, p, stamps,
                                      schedule_report);
    }

    template <bool Reporting, class Base>
    static void run_one(Base base, const Limb &limb, unsigned width, Version v, const Policy &p,
                        Stamps *stamps = nullptr, ScheduleReport *schedule_report = nullptr) {
        if (v == Version::A) {
            invoke<false, Reporting>(base, limb, width, p, stamps, schedule_report);
        } else if (p.global_prefetch && v == Version::B1) {
            invoke<true, Reporting>(base, limb, width, p, stamps, schedule_report);
        } else {
            PrefetchSchedule<Base> schedule(p, std::move(base));
            invoke<false, Reporting>(schedule, limb, width, p, stamps, schedule_report);
        }
    }

    template <bool Global, bool Reporting, class Schedule>
    static void invoke(Schedule &schedule, const Limb &limb, unsigned width, const Policy &p, Stamps *stamps,
                       ScheduleReport *report) {
        using Memory = ExperimentPrimitives<Schedule, Global, Reporting>;
        using Kernel = NttKernelImpl<Transform, Memory>;
        if constexpr (Memory::trace)
            if (!report)
                throw std::logic_error("missing schedule observer");
        Memory memory{schedule, limb, p.V, p.D, width, stamps, report};
        typename Kernel::Counters counters{{memory}};
        constexpr auto mode = Reporting ? ::Mode::Report : ::Mode::Timing;
        ::Workload<Kernel, mode>::run_one(counters);
    }

    template <RunMode M>
    static void run(const Config &cfg, std::vector<Poly> &a, Version v, const Policy &p,
                    unsigned REPS, ExperimentSink<M> &sink, std::vector<Stamps> &times) {
        for (unsigned j = 0; j < REPS; ++j) {
            for (std::size_t t = 0; t < a.size(); ++t) {
                Stamps *row = nullptr;
                if constexpr (M == RunMode::Stage)
                    row = &times[j * a.size() + t];
                run_one(a[t], cfg.limb(t), v, p, sink, row);
            }
        }
    }
};

} // namespace ntt
