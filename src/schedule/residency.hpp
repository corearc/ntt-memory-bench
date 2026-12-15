#pragma once
#include "baseline.hpp"
#include <unordered_set>

namespace ntt {
// The explicit-memory implementation of baseline. Retain all the stage's
// constants when possible, otherwise release each pair after its chunk.
template <class Memory, class Report> class Residency : public Baseline<Memory> {
    using Baseline<Memory>::mem;
    Report report;
    unsigned V, available;
    bool packed = false, keep = false;
    unsigned w = 0, ratio = 0, x = 0, y = 0;
    std::vector<unsigned> pinned;
    std::unordered_set<unsigned> pending;
    unsigned lookahead = 0;
    unsigned incoming_coeff = 0, outgoing_coeff = 0, outgoing_tw = 0;

    unsigned workspace(unsigned half) const {
        if (half < V)
            return 3;
        unsigned resident = 2 * (half / V) + 2;
        return resident <= available ? resident : 4;
    }

public:
    Residency(Memory &memory, unsigned width, unsigned available_registers, Report callback)
        : Baseline<Memory>(memory), report(callback), V(width), available(available_registers) {}
    void begin_stage(unsigned s) {
        unsigned half = StepDesc{s, 0}.half();
        packed = half < V;
        keep = packed || 2 * (half / V) + 2 <= available;
        lookahead = available - workspace(half);
    }
    // Reserve the entire baseline working set. Early copies occupy spare
    // registers only and are charged exactly once, at the issuing step.
    void hint(StepDesc from, StepDesc target, Object obj, unsigned index) {
        if (from.i(N) == target.i(N) || pending.size() >= lookahead || mem.contains(obj, index))
            return;
        bool cross = from.stage != target.stage;
        if (cross) {
            // Only carry vectors into the next stage, with room for both
            // stages' working sets. A logical issue can still be a no-op.
            if (target.stage != from.stage + 1 ||
                pending.size() >= available - workspace(target.half()))
                return;
            if (obj == Object::coeff) {
                // issue precedes exec. Even the last producer of the packed
                // vector must have committed it before we may read it back.
                unsigned last = std::min(N, (index / V + 1) * V) - 1;
                if (last / (2 * from.half()) >= from.block)
                    return;
                ++outgoing_coeff;
            } else {
                // Smaller tables share vector 0 with the current stage.
                if (target.half() < V)
                    return;
                ++outgoing_tw;
            }
        } else if (obj == Object::coeff && index / V == 2 * from.half() * from.block / V) {
            return;
        }
        mem.position(from, 0);
        pending.insert(mem.load(obj, index, true));
    }
    Operands load(Chunk c) {
        mem.position(c.step, c.j);
        w = mem.load(Object::root, c.tw);
        ratio = mem.load(Object::shoup, c.tw);
        if (keep && c.step.block == 0 && (!packed || c.step.stage == 1)) {
            pinned.push_back(w);
            pinned.push_back(ratio);
        }
        x = mem.load(Object::coeff, c.lo);
        y = mem.load(Object::coeff, c.hi);
        if (!pending.empty()) {
            for (auto r : {w, ratio, x, y})
                pending.erase(r);
        }
        return this->template operands<true>(c);
    }
    void store(Chunk c) {
        Baseline<Memory>::store(c);
        // Commit after the last small block sharing the same coefficient vector.
        if (!packed || (c.hi + c.count) % V == 0 || c.hi + c.count == N) {
            mem.store(x);
            mem.release(x);
            if (x != y) {
                mem.store(y);
                mem.release(y);
            }
        }
        if (!keep) {
            mem.release(w);
            mem.release(ratio);
        }
    }
    void end_stage(unsigned s) {
        if (2 * StepDesc{s, 0}.half() >= V || s == LOGN) {
            for (auto r : pinned)
                mem.release(r);
            pinned.clear();
        }
        if (pending.size() != outgoing_coeff + outgoing_tw)
            throw std::logic_error("unconsumed prefetch");
        auto stats = mem.end_stage();
        unsigned vectors = (N + V - 1) / V;
        if (stats.butterflies != N / 2 ||
            stats.loads[unsigned(Object::coeff)] + incoming_coeff != vectors + outgoing_coeff ||
            stats.stores != vectors || stats.reads != 16 * N || stats.writes != 8 * N)
            throw std::logic_error("incomplete baseline stage");
        incoming_coeff = outgoing_coeff;
        outgoing_coeff = outgoing_tw = 0;
        report(s, stats, packed ? "packed" : keep ? "resident" : "stream");
    }
};
} // namespace ntt
