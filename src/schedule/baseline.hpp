#pragma once
#include "../ntt_kernel.hpp"
#include "../memory/memory_model.hpp"

namespace ntt {
// Direct access requires no software allocation. Keep the CPU source trace
// in historical high/low order and the explicit vector trace in low/high order.
template <class Memory> class Baseline {
protected:
    Memory &mem;
    template <bool LowFirst> Operands operands(Chunk c) {
        auto w = mem.read(Object::root, c.tw, c.count);
        auto ratio = mem.read(Object::shoup, c.tw, c.count);
        Word *x, *y;
        if constexpr (LowFirst) {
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
    void prologue() {}
    void epilogue() {}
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
