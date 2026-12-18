#pragma once
#include "hbm_timing.hpp"

namespace ntt::timing {
struct ComputeConfig {
    Word lanes, mul, add, sub, ii;
};

class ComputeTiming {
    ComputeConfig cfg;
    Word next = 0;
public:
    std::vector<Span> busy;
    explicit ComputeTiming(ComputeConfig config) : cfg(config) {}
    Span issue(Word earliest) {
        Word start = std::max(earliest, next);
        next = start + cfg.ii;
        busy.push_back({start, start + cfg.mul + std::max(cfg.add, cfg.sub)});
        return busy.back();
    }
};
} // namespace ntt::timing
