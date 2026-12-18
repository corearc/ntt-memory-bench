#pragma once
#include "../memory/memory_model.hpp"

namespace ntt {
// Direct access requires no software allocation. Keep the CPU source trace
// in historical high/low order and the explicit vector trace in low/high order.
template <class Memory> class Baseline {
protected:
    Memory &mem;
    template <bool Explicit> Operands operands(Chunk c) {
        const Word *w, *ratio;
        if constexpr (montgomery) {
            w = mem.read(Object::root, c.tw, c.count);
            ratio = nullptr;
        } else if constexpr (Explicit && interleaved) {
            if (mem.paired()) {
                w = mem.read(Object::twiddle, 2 * c.tw, 2 * c.count);
                ratio = w + 1;
            } else {
                w = mem.read(Object::root, c.tw, 1);
                ratio = mem.read(Object::shoup, c.tw, 1);
            }
        } else {
            w = mem.read(Object::root, c.tw, c.count);
            ratio = mem.read(Object::shoup, c.tw, c.count);
        }
        Word *x, *y;
        if constexpr (Explicit) {
            x = mem.edit(Object::coeff, c.lo, c.count);
            y = mem.edit(Object::coeff, c.hi, c.count);
        } else {
            y = mem.edit(Object::coeff, c.hi, c.count);
            x = mem.edit(Object::coeff, c.lo, c.count);
        }
        return {x, y, w, ratio};
    }

public:
    explicit Baseline(Memory &memory) : mem(memory) {}
    void hint(StepDesc from, StepDesc target, Object obj, unsigned index) {
        mem.hint(from, target, obj, index);
    }
    void begin_stage(unsigned) {}
    void step(StepDesc) {}
    Operands load(Chunk c) {
        mem.position(c.step, c.j);
        return operands<false>(c);
    }
    void store(Chunk c) {
        mem.computed(c.count);
        mem.write(Object::coeff, c.lo, c.count);
        mem.write(Object::coeff, c.hi, c.count);
    }
    void end_stage(unsigned) {}
};
} // namespace ntt
