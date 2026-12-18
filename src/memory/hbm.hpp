#pragma once
#include "memory_model.hpp"

namespace ntt::vrf {
// Backing storage for explicit vector transfers. A short final vector still
// occupies V words on the modeled bus, but padding never touches host memory.
class HBM {
    Regions regions;
    unsigned V;

public:
    HBM(Regions backing, unsigned width) : regions(backing), V(width) {}
    Word address(unsigned obj, unsigned vec) const {
        return regions.at(obj).base + Word(vec) * V * word_stride(Object(obj)) * sizeof(Word);
    }
    bool writable(unsigned obj) const { return regions.at(obj).destination != nullptr; }

    void load(unsigned obj, unsigned vec, Word *lanes) const {
        const unsigned start = vec * V, valid = std::min(V, region_words(obj) - start);
        // AoS uses physical twiddle vectors unless a transfer is just one word.
        const unsigned stride = word_stride(Object(obj));
        if (stride != 1 && V != 1)
            throw std::logic_error("noncontiguous HBM transfer");
        std::copy_n(regions.at(obj).source + start * stride, valid, lanes);
        std::fill(lanes + valid, lanes + V, 0);
    }
    void store(unsigned obj, unsigned vec, const Word *lanes) {
        const unsigned start = vec * V;
        std::copy_n(lanes, std::min(V, N - start), regions.at(obj).destination + start);
    }
};
} // namespace ntt::vrf
