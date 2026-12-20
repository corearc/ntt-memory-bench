#pragma once
#include "../workload/ntt_kernel.hpp"
#include <iostream>
#include <vector>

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

struct Config {
    unsigned batches, components, LIMBS, V, capacity, temporary;
    Word seed, trace;
    bool simulate;
    std::vector<Limb> moduli;

    std::size_t count() const { return std::size_t(batches) * components * LIMBS; }
    const Limb &limb(std::size_t id) const { return moduli[id % LIMBS]; }
    void fill(Poly &a, std::size_t id) const {
        // All residues of the same polynomial originate in the same integer stream.
        input(a, seed + (id / LIMBS) * UINT64_C(0x9e3779b97f4a7c15), limb(id).q);
    }
    unsigned vectors() const { return (N + V - 1) / V; }
    unsigned slots() const { return std::min(capacity, temporary + 2 * vectors()); }

    explicit Config(std::istream &in) {
        if (!(in >> batches >> components >> LIMBS >> seed >> V >> capacity >> temporary >> trace)
            || !batches || batches > 512 || !components || components > 3 || !LIMBS || LIMBS > 64
            || !V || V > 131072 || (V & (V - 1)) || capacity > 1048576 || temporary >= capacity
            || capacity - temporary < (V >= N ? 2u : 3u))
            throw std::invalid_argument("invalid workload or VRF dimensions");
        for (unsigned l = 0; l < LIMBS; ++l) {
            Word q, psi;
            if (!(in >> q >> psi))
                throw std::invalid_argument("missing limb");
            moduli.emplace_back(q, psi);
        }
        if (!(in >> simulate))
            throw std::invalid_argument("missing timing mode");
    }
};
} // namespace ntt
