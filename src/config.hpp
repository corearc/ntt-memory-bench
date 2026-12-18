#pragma once
#include "../workload/ntt_kernel.hpp"
#include <vector>
#include <chrono>
#include <string>
#include <iostream>

namespace ntt {
#ifndef LOG_POINTS
#define LOG_POINTS 16
#endif
inline constexpr unsigned LOGN = LOG_POINTS;
static_assert(LOGN >= 1 && LOGN <= 17);
inline constexpr unsigned N = 1u << LOGN;
inline constexpr std::size_t bytes = N * sizeof(Word);
using Poly = std::array<Word, N>;
using Limb = LimbTables<N>;
inline constexpr auto &kSteps = ::step_stream<N, LOGN>;
using Clock = std::chrono::steady_clock;
using Stamps = std::array<Clock::time_point, LOGN + 1>;
enum class RunMode { Timing, Report, Stage };
enum class Version { A, B0, B1 };
inline auto ns(Clock::time_point from, Clock::time_point to) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(to - from).count();
}

struct Policy {
    unsigned D = 0, first = 1, last = LOGN, interval = 1, V = 64;
    bool root = true, shoup = !montgomery, operands = false, cross = false, global_prefetch = false;
};

struct Config {
    unsigned batches, components, LIMBS, replay_reps;
    Word seed;
    Policy policy;
    std::vector<Limb> moduli;
    std::size_t count() const { return std::size_t(batches) * components * LIMBS; }
    const Limb &limb(std::size_t id) const { return moduli[id % LIMBS]; }
    void fill(Poly &a, std::size_t id) const {
        // All residues of the same polynomial originate in the same integer stream.
        input(a, seed + (id / LIMBS) * UINT64_C(0x9e3779b97f4a7c15), limb(id).q);
    }
    explicit Config(std::istream &in) {
        auto &p = policy;
        if (!(in >> batches >> components >> LIMBS >> seed >> p.D >> p.first >> p.last >>
              p.interval >> p.root >> p.shoup >> p.cross >> p.operands >> p.V >>
              p.global_prefetch >> replay_reps) ||
            !replay_reps || replay_reps > 100000 || !batches || batches > 512 || !components ||
            components > 3 || !LIMBS || LIMBS > 64 || p.first > p.last || p.last >= LOGN ||
            !p.interval || p.interval > N || (!p.global_prefetch && p.D > N) ||
            (montgomery && p.shoup) ||
            (p.global_prefetch && (!p.cross || !p.root || (!montgomery && !p.shoup) ||
                                   !p.operands || p.first != 0 ||
                                   p.last + 1 != LOGN || p.interval != 1)) ||
            !(p.root || p.shoup || p.operands) || !p.V || p.V > 131072 || (p.V & (p.V - 1)))
            throw std::invalid_argument("invalid workload");
        // CLI and memory traces are zero-based. StepDesc and schedule reports use 1..LOGN.
        ++p.first;
        ++p.last;
        moduli.reserve(LIMBS);
        for (unsigned l = 0; l < LIMBS; ++l) {
            Word q, psi;
            if (!(in >> q >> psi))
                throw std::invalid_argument("missing limb");
            moduli.emplace_back(q, psi);
        }
    }
};

inline Policy policy_for(const Config &cfg, Version v) {
    auto p = cfg.policy;
    if (v != Version::B1)
        p.D = 0;
    return p;
}

} // namespace ntt
