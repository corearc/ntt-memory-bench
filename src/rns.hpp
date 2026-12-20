#pragma once
#include "reference.hpp"
#include "schedule/baseline.hpp"
#include <memory>

namespace ntt {
struct Transform {
    static constexpr uint32_t LOGN = ntt::LOGN, N = ntt::N, REPS = 1;
};
using Kernel = NttKernelImpl<Transform, Baseline>;

inline void run_one(const Config &cfg, Word id, Poly &data, vrf::Output &out,
                    timing::CycleModel *cycles) {
    vrf::VRF memory(cfg, out, id, bind_regions(cfg, id, data), cycles);
    Baseline baseline(cfg, cfg.limb(id), memory);
    Kernel::Counters counters{{baseline}};
    Workload<Kernel, Mode::Report>::run_one(counters);
    memory.finish();
}

// The innermost index is the limb. Validation visits each limb once with
// four input patterns. Measurement visits every batch and component.
inline void replay(const Config &cfg, vrf::Output &out, timing::CycleModel *cycles,
                   bool check = false, std::ostream *dense = nullptr) {
    auto data = std::make_unique<Poly>(), expected = std::make_unique<Poly>();
    for (Word id = 0; id < (check ? cfg.LIMBS : cfg.count()); ++id) {
        const auto &limb = cfg.limb(id);
        for (unsigned trial = 0; trial < (check ? 4u : 1u); ++trial) {
            cfg.fill(*data, id);
            if (trial == 1) data->fill(0);
            if (trial == 2) { data->fill(0); data->back() = 1; }
            if (trial == 3) data->fill(limb.q - 1);
            *expected = *data;
            reference(*expected, limb);
            run_one(cfg, id, *data, out, cycles);
            auto diff = std::mismatch(data->begin(), data->end(), expected->begin());
            if (diff.first != data->end())
                throw std::runtime_error("wrong NTT " + std::to_string(id) + " coefficient " +
                                         std::to_string(diff.first - data->begin()));
            if (dense)
                for (Word x : *data)
                    for (unsigned k = 0; k < 8; ++k)
                        dense->put(char(x >> (k * 8)));
        }
    }
}
} // namespace ntt
