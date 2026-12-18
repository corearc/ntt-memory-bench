#pragma once
#include "memory_model.hpp"
#include "../config.hpp"

namespace ntt {
// Native and stage builds retain actual software hints but no event logging.
struct NoStats {
    void event(StepDesc, Op, Object, unsigned) {}
    void hint(StepDesc, StepDesc, Object, unsigned, const Word *p) { cpu_prefetch(p); }
};

template <RunMode M> struct ExperimentSink : NoStats {
    static_assert(M == RunMode::Timing || M == RunMode::Stage);
    static void signature(unsigned round, const char *name, unsigned REPS,
                          const std::vector<Stamps> &times, Word elapsed_ns) {
        std::cout << round << ',' << name << ',' << REPS;
        if constexpr (M == RunMode::Stage) {
            for (unsigned s = 0; s < LOGN; ++s) {
                Word total = 0;
                for (const auto &row : times)
                    total += ns(row[s], row[s + 1]);
                std::cout << ',' << total;
            }
        } else
            std::cout << ',' << elapsed_ns;
        std::cout << '\n';
    }
};

template <RunMode M> class DirectMemory {
    Regions regions;
    ExperimentSink<M> &watch;
    StepDesc sd{};

public:
    DirectMemory(Poly &a, const Limb &m, ExperimentSink<M> &sink)
        : regions(bind_regions(a, m)), watch(sink) {}
    void position(StepDesc step, unsigned) { sd = step; }
    Region access(Object obj, unsigned i, unsigned count) {
        if constexpr (M == RunMode::Report) {
            if (count != 1)
                throw std::logic_error("scalar replay required");
            watch.event(sd, Op::load, obj, i);
        }
        const auto &r = regions[unsigned(obj)];
        return {r.source + i * word_stride(obj), r.destination ? r.destination + i : nullptr, 0};
    }
    void computed(unsigned) {}
    void write(Object obj, unsigned i, unsigned) {
        if constexpr (M == RunMode::Report)
            watch.event(sd, Op::store, obj, i);
    }
    void hint(StepDesc from, StepDesc target, Object obj, unsigned i) {
        watch.hint(from, target, obj, i, regions[unsigned(obj)].source + i * word_stride(obj));
    }
};
} // namespace ntt
