#pragma once
#include "../config.hpp"

namespace ntt {
inline constexpr const char *names[]{"coeff", "root"};
inline constexpr unsigned object_count = 2;

struct Region {
    const Word *source;
    Word *destination; // null for the read-only Montgomery table
    Word base;
};
using Regions = std::array<Region, object_count>;

// Coefficients are private to each NTT. Tables are shared by limb.
// Pad both regions to whole vectors, even when N is smaller than V.
inline Regions bind_regions(const Config &cfg, Word id, Poly &a) {
    const Word stride = Word(cfg.vectors()) * cfg.V * sizeof(Word);
    return {{{a.data(), a.data(), id * stride},
             {cfg.limb(id).words.data(), nullptr, (cfg.count() + id % cfg.LIMBS) * stride}}};
}
} // namespace ntt
