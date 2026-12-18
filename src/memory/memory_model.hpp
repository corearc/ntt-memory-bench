#pragma once
#include "../config.hpp"

namespace ntt {
enum class Op { load, store, prefetch };
inline constexpr const char *names[]{"coeff", "root", "shoup", "twiddle"};

struct Region {
    const Word *source;
    Word *destination; // null for read-only storage
    Word base;
};
// CPU requests remain separate logical fields. A VRF transfer may instead
// address a contiguous run of interleaved words (Object::twiddle).
inline constexpr unsigned logical_objects = 1 + tw_words, object_count = 4;
inline constexpr unsigned region_words(unsigned obj) {
    if (montgomery && obj >= logical_objects)
        return 0;
    return obj == unsigned(Object::twiddle) ? 2 * N : N;
}
inline constexpr unsigned word_stride(Object obj) {
    return obj == Object::root || obj == Object::shoup ? tw_stride : 1;
}
using Regions = std::array<Region, object_count>;

inline Regions bind_regions(Poly &a, const Limb &m, Word coeff_base = 0, Word table_base = 0,
                            Word stride = bytes) {
    Regions regions{};
    regions[unsigned(Object::coeff)] = {a.data(), a.data(), coeff_base};
    regions[unsigned(Object::root)] = {m.at(Object::root, 0), nullptr, table_base};
    if constexpr (!montgomery) {
        regions[unsigned(Object::shoup)] = {
            m.at(Object::shoup, 0), nullptr, table_base + (interleaved ? sizeof(Word) : stride)};
        if constexpr (interleaved)
            regions[unsigned(Object::twiddle)] = {m.words.data(), nullptr, table_base};
    }
    return regions;
}

// Compile-time interface. A view remains live through the matching write.
// A model can additionally support explicit load/store/release or hints.
template <class Storage> class MemoryModel : public Storage {
public:
    using Storage::Storage;
    const Word *read(Object obj, unsigned index, unsigned count) {
        return this->access(obj, index, count).source;
    }
    Word *edit(Object obj, unsigned index, unsigned count) {
        auto view = this->access(obj, index, count);
        if (!view.destination)
            throw std::logic_error("read-only region");
        return view.destination;
    }
};
} // namespace ntt
