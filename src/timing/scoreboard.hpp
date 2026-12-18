#pragma once
#include "../statistics/counters.hpp"

namespace ntt::timing {
// Key physical lifetime by register, and coefficient RAW dependencies by
// element. Two disjoint small blocks can update the same vector concurrently.
class Scoreboard {
    struct Register {
        Word free = 0, loaded = 0, last_use = 0, allocation = vrf::none;
    };
    std::vector<Register> regs;
    std::vector<Word> written;
public:
    explicit Scoreboard(unsigned slots) : regs(slots), written(N) {}
    Word allocate(unsigned r, Word allocation, Word earliest) {
        auto &reg = regs.at(r);
        reg.free = std::max(reg.free, earliest);
        reg.allocation = allocation;
        reg.last_use = reg.free;
        return reg.free;
    }
    void load(unsigned r, Word ready) { regs.at(r).loaded = ready; }
    Word ready(unsigned r, Word allocation, unsigned object, unsigned index, unsigned count) const {
        auto &reg = regs.at(r);
        if (reg.allocation != allocation)
            throw std::logic_error("cycle model: stale VR allocation");
        Word t = reg.loaded;
        if (object == vrf::coeff)
            for (unsigned i = index; i < index + count; ++i)
                t = std::max(t, written.at(i));
        return t;
    }
    void use(unsigned r, Word ready) {
        auto &reg = regs.at(r);
        reg.last_use = std::max(reg.last_use, ready);
    }
    void write(unsigned r, unsigned index, unsigned count, Word ready) {
        use(r, ready);
        for (unsigned i = index; i < index + count; ++i)
            written.at(i) = ready;
    }
    Word last(unsigned r) const { return regs.at(r).last_use; }
    Word release(unsigned r, Word earliest) {
        auto &reg = regs.at(r);
        reg.free = std::max(earliest, reg.last_use);
        reg.allocation = vrf::none;
        return reg.free;
    }
};
} // namespace ntt::timing
