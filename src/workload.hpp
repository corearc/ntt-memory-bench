#pragma once
#include "memory/direct.hpp"
#include "schedule/global_prefetch.hpp"
#include <memory>

namespace ntt {
inline void verify(const Poly &got, const Poly &expected, std::size_t id) {
    auto diff = std::mismatch(got.begin(), got.end(), expected.begin());
    if (diff.first != got.end())
        throw std::runtime_error("wrong NTT " + std::to_string(id) + " coefficient " +
                                 std::to_string(diff.first - got.begin()));
}

struct Workload {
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

    template <Mode M>
    static void run_one(Poly &data, const Limb &limb, Version v, const Policy &p, Sink<M> &sink,
                        Stamps *stamps = nullptr, ScheduleReport *schedule_report = nullptr) {
        MemoryModel<DirectMemory<M>> memory(data, limb, sink);
        // Keep the scalar source-order CPU trace. Native code may vectorize.
        unsigned width = M == Mode::Report ? 1 : p.V;
        run_one<M == Mode::Report>(Baseline{memory}, limb.q, width, v, p, stamps, schedule_report);
    }

    template <bool Reporting, class Base>
    static void run_one(Base base, Word q, unsigned width, Version v, const Policy &p,
                        Stamps *stamps = nullptr, ScheduleReport *schedule_report = nullptr) {
        if (v == Version::A) {
            NttKernel::run(q, width, base, stamps);
        } else if (p.global_prefetch && v == Version::B1) {
            GlobalPrefetchSchedule<Base, Reporting> schedule(p, std::move(base), schedule_report);
            NttKernel::run(q, width, schedule, stamps);
        } else {
            PrefetchSchedule<Base> schedule(p, std::move(base));
            NttKernel::run(q, width, schedule, stamps);
        }
    }

    template <Mode M>
    static void run(const Config &cfg, std::vector<Poly> &a, Version v, const Policy &p,
                    unsigned REPS, Sink<M> &sink, std::vector<Stamps> &times) {
        for (unsigned j = 0; j < REPS; ++j) {
            for (std::size_t t = 0; t < a.size(); ++t) {
                Stamps *row = nullptr;
                if constexpr (M == Mode::Stage)
                    row = &times[j * a.size() + t];
                run_one(a[t], cfg.limb(t), v, p, sink, row);
            }
        }
    }
};

} // namespace ntt
