#pragma once
#include "../memory/vrf.hpp"

namespace ntt {
// Keep small stage tables together in one vector. Larger tables remain
// resident for the stage if they fit alongside the two input vectors.
class Residency {
    vrf::VRF &mem;
    const Config &cfg;
    bool packed = false, keep = false;
    unsigned w = 0, x = 0, y = 0;
    std::vector<unsigned> pinned;

public:
    Residency(vrf::VRF &memory, const Config &config) : mem(memory), cfg(config) {}

    void begin_stage(unsigned s) {
        const unsigned half = StepDesc{s, 0}.half();
        packed = half < cfg.V;
        const unsigned needed = (packed ? 1 : 2) + std::max(1u, half / cfg.V);
        keep = needed <= cfg.capacity - cfg.temporary;
    }

    void load(Chunk c) {
        mem.position(c.step, c.j);
        w = mem.load(Object::root, c.tw);
        if (keep && c.step.block == 0 && (!packed || c.step.stage == 1))
            pinned.push_back(w);
        x = mem.load(Object::coeff, c.lo);
        y = mem.load(Object::coeff, c.hi);
    }

    void store(Chunk c) {
        // Only the last small block touching a coefficient vector commits it.
        if ((c.hi + c.count) % cfg.V == 0 || c.hi + c.count == N) {
            mem.store(x);
            mem.release(x);
            if (x != y) {
                mem.store(y);
                mem.release(y);
            }
        }
        if (!keep)
            mem.release(w);
    }

    void end_stage(unsigned s) {
        if (2 * StepDesc{s, 0}.half() >= cfg.V || s == LOGN) {
            for (auto r : pinned)
                mem.release(r);
            pinned.clear();
        }
        mem.end_stage(cfg, s, packed ? "packed" : keep ? "resident" : "stream");
    }
};
} // namespace ntt
