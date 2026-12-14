#pragma once
#include "memory_model.hpp"
#include "../steps.hpp"

namespace ntt {
// Native and stage builds retain actual software hints but no event logging.
struct NoStats {
    void event(StepDesc, Op, Object, unsigned) {}
    void hint(StepDesc, StepDesc, Object, unsigned, const Word *p) {
#if defined(__clang__) || defined(__GNUC__)
        __builtin_prefetch(p, 0, 3);
#else
#error "This benchmark needs a compiler with __builtin_prefetch"
#endif
    }
};

template <Mode M> struct Sink : NoStats {
    static_assert(M == Mode::Timing || M == Mode::Stage);
    static void signature(unsigned round, const char *name, unsigned REPS,
                          const std::vector<Stamps> &times, Word elapsed_ns) {
        std::cout << round << ',' << name << ',' << REPS;
        if constexpr (M == Mode::Stage) {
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

template <Mode M> class DirectMemory {
    Regions regions;
    Sink<M> &watch;
    StepDesc sd{};

public:
    DirectMemory(Poly &a, const Limb &m, Sink<M> &sink)
        : regions(bind_regions(a, m)), watch(sink) {}
    void position(StepDesc step, unsigned) { sd = step; }
    Region access(Object obj, unsigned i, unsigned count) {
        if constexpr (M == Mode::Report) {
            if (count != 1)
                throw std::logic_error("scalar replay required");
            watch.event(sd, Op::load, obj, i);
        }
        const auto &r = regions[unsigned(obj)];
        return {r.source + i, r.destination ? r.destination + i : nullptr, 0};
    }
    void computed(unsigned) {}
    void write(Object obj, unsigned i, unsigned) {
        if constexpr (M == Mode::Report)
            watch.event(sd, Op::store, obj, i);
    }
    void hint(StepDesc from, StepDesc target, Object obj, unsigned i) {
        watch.hint(from, target, obj, i, regions[unsigned(obj)].source + i);
    }
};
} // namespace ntt
