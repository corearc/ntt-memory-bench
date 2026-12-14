#pragma once
#include "../math.hpp"

namespace ntt {
enum class Object : unsigned { coeff, root, shoup };
enum class Op { load, store, prefetch };
inline constexpr const char *names[]{"coeff", "root", "shoup"};

struct Region {
    const Word *source;
    Word *destination; // null for read-only storage
    Word base;
};
inline constexpr unsigned object_count = 3;
using Regions = std::array<Region, object_count>;

inline Regions bind_regions(Poly &a, const Limb &m, Word coeff_base = 0, Word table_base = 0,
                            Word stride = bytes) {
    return {{{a.data(), a.data(), coeff_base},
             {m.root.data(), nullptr, table_base},
             {m.shoup.data(), nullptr, table_base + stride}}};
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
