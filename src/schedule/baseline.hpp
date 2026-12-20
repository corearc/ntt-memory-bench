#pragma once
#include "residency.hpp"

namespace ntt {
// The binding lives for a single call to Workload::run_one. The VRF emits
// the same ordered events for functional replay, serial and pipeline timing.
struct Baseline {
    struct Binding { Baseline &memory; };
    static constexpr bool global_prefetch = false, time_steps = false;
    unsigned V;
    const Limb &tables;
    vrf::VRF &mem;
    Residency residency;

    Baseline(const Config &cfg, const Limb &limb, vrf::VRF &memory)
        : V(cfg.V), tables(limb), mem(memory), residency(mem, cfg) {}

    void begin_stage(unsigned s) { residency.begin_stage(s); }
    void end_stage(unsigned s) { residency.end_stage(s); }
    bool tw_cached(unsigned) const { return true; } // Original harness counter convention.

    Operands load_pair(Chunk c) {
        residency.load(c);
        const auto *w = mem.read(Object::root, c.tw, c.count);
        return {mem.edit_coeff(c.lo, c.count), mem.edit_coeff(c.hi, c.count), w};
    }
    void store_pair(Chunk c, Operands) {
        mem.computed(c.count);
        mem.write(Object::coeff, c.lo, c.count);
        mem.write(Object::coeff, c.hi, c.count);
        residency.store(c);
    }
};
} // namespace ntt
