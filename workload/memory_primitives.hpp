#pragma once
#include <algorithm>
#include <array>
#include <cstdint>
#include <stdexcept>
#include <type_traits>

struct StepDesc {
    uint16_t stage, block;
    constexpr StepDesc(unsigned s = 0, unsigned b = 0) : stage(s), block(b) {}
    constexpr unsigned half() const { return 1u << (stage - 1); }
    constexpr unsigned i(unsigned n) const { return n - (n >> (stage - 1)) + block; }
};

// A view covers only the current chunk, even if the block exceeds the VRF.
struct Chunk {
    StepDesc step;
    unsigned j, count, lo, hi, tw;
};
struct Operands {
    uint64_t *x, *y;
    const uint64_t *w, *ratio;
};

namespace ntt {
using Word = uint64_t;
using Wide = __uint128_t;
enum class Object : unsigned { coeff, root, shoup, twiddle };

#ifdef NTT_SHOUP
inline constexpr bool montgomery = false;
#else
inline constexpr bool montgomery = true;
#endif
inline constexpr unsigned tw_words = montgomery ? 1 : 2;

// Positive q^{-1} modulo 2^64. Each Newton iteration doubles the number
// of correct low bits, starting with one bit for any odd modulus.
inline constexpr Word inverse_mod_2_64(Word q) {
    Word inv = 1;
    for (int i = 0; i < 6; ++i)
        inv *= 2 - q * inv;
    return inv;
}

// Only the twiddle is encoded as w * 2^64 mod q. The low halves of
// product and m*q match, so their difference is divisible by 2^64.
inline Word montgomery_mul(Word y, Word w_mont, Word q, Word q_inv) {
    const Wide product = Wide(y) * w_mont;
    const Word m = Word(product) * q_inv;
    const Word hi = product >> 64;
    const Word correction = (Wide(m) * q) >> 64;
    // Both high halves are below q. Correct a borrow without signed casts.
    return hi - correction + (hi < correction ? q : 0);
}

// One flat allocation, with no struct padding. The same mapping drives native
// loads, software hints and simulated byte addresses.
#ifdef NTT_TWIDDLE_AOS
inline constexpr bool interleaved = true;
#else
inline constexpr bool interleaved = false;
#endif
inline constexpr unsigned tw_stride = interleaved ? 2 : 1;
static_assert(!montgomery || !interleaved, "AoS requires Shoup multiplication");

inline Word power(Word a, Word b, Word q) {
    Word v = 1;
    while (b) {
        if (b & 1)
            v = Wide(v) * a % q;
        a = Wide(a) * a % q;
        b >>= 1;
    }
    return v;
}

template <std::size_t Size> struct alignas(128) LimbTables {
    Word q, psi, q_inv;
    alignas(128) std::array<Word, tw_words * Size> words;

    static constexpr unsigned offset(Object obj, unsigned k) {
        return tw_stride * k + (obj == Object::shoup ? (interleaved ? 1 : Size) : 0);
    }
    const Word *at(Object obj, unsigned k) const { return words.data() + offset(obj, k); }

    LimbTables(Word modulus, Word generator)
        : q(modulus), psi(generator), q_inv(montgomery ? inverse_mod_2_64(q) : 0) {
        if (q < 3 || q >= (Word(1) << 62) || q % (2 * Size) != 1 || power(psi, Size, q) != q - 1)
            throw std::invalid_argument("invalid NTT modulus or root");
        // Incorporate the negacyclic twist into the stage roots.
        const Word one = montgomery ? (Wide(1) << 64) % q : 1;
        words[offset(Object::root, 0)] = one;
        for (unsigned half = 1; half < Size; half *= 2) {
            Word w = power(psi, Size / (2 * half), q);
            const Word omega = Wide(w) * w % q;
            // Keep omega ordinary so the recurrence preserves a single R factor.
            if constexpr (montgomery)
                w = Wide(w) * one % q;
            for (unsigned j = 0; j < half; ++j) {
                words[offset(Object::root, half + j)] = w;
                w = Wide(w) * omega % q;
            }
        }
        if constexpr (!montgomery)
            for (unsigned k = 0; k < Size; ++k)
                words[offset(Object::shoup, k)] = (Wide(*at(Object::root, k)) << 64) / q;
    }
};

template <std::size_t Size> void bit_reverse(std::array<Word, Size> &a) {
    for (unsigned i = 1, j = 0; i < Size; ++i) {
        unsigned bit = Size >> 1;
        while (j & bit) {
            j ^= bit;
            bit >>= 1;
        }
        j ^= bit;
        if (i < j)
            std::swap(a[i], a[j]);
    }
}

template <std::size_t Size> void input(std::array<Word, Size> &a, Word state, Word q) {
    if (!state)
        state = ~Word(0);
    for (Word &x : a) {
        state ^= state << 13;
        state ^= state >> 7;
        state ^= state << 17;
        x = state % q;
    }
    a.front() = 0;
    a[1] = q - 1;
    bit_reverse(a);
}

inline void cpu_prefetch(const Word *address) {
    __builtin_prefetch(address, 0, 3);
}

// Global and filtered schedules use the same block and twiddle addresses.
template <class Memory> void prefetch_operand_pair(Memory &m, StepDesc from, StepDesc sd) {
    const unsigned lo = 2 * sd.half() * sd.block;
    m.hint(from, sd, Object::coeff, lo);
    m.hint(from, sd, Object::coeff, lo + sd.half());
}

template <class Memory>
void prefetch_twiddle(Memory &m, StepDesc from, StepDesc sd, unsigned j, bool root = true,
                      bool shoup = true) {
    if (root)
        m.hint(from, sd, Object::root, sd.half() + j);
    if (!montgomery && shoup)
        m.hint(from, sd, Object::shoup, sd.half() + j);
}

template <class Memory> void prefetch_stage_twiddle(Memory &m, StepDesc from, StepDesc sd) {
    prefetch_twiddle(m, from, sd, 0);
}

// Default single-limb binding. Only the standalone specialization owns arrays.
// Research runs pass their own binding to run_one, with no global active model.
template <class Config> struct DirectPrimitives {
    static constexpr bool global_prefetch = true;
    static constexpr bool trace = false;
    static constexpr bool time_steps = true;
    static constexpr unsigned V = Config::V, D = Config::D, width = V;
    static constexpr Word q = 1152921504577486849ULL;
    struct Binding {
        static DirectPrimitives memory;
    };

    alignas(64) std::array<Word, Config::N> coeff;
    LimbTables<Config::N> tables{q, power(787073698427430429ULL, 65536 / Config::N, q)};
    DirectPrimitives() { input(coeff, 0x82f10c6e4b9d3a75ULL, q); }

    void begin_stage(unsigned) {}
    void end_stage(unsigned) {}
    void hint(StepDesc, StepDesc, Object obj, unsigned index) {
        if (obj == Object::coeff)
            cpu_prefetch(&coeff[index]);
        else
            cpu_prefetch(tables.at(obj, index));
    }
    Operands load_pair(Chunk c) {
        return {&coeff[c.lo], &coeff[c.hi], tables.at(Object::root, c.tw),
                montgomery ? nullptr : tables.at(Object::shoup, c.tw)};
    }
    void store_pair(Chunk c, Operands pair) {
        // Preserve the standalone compiler barrier once per complete block.
        if (c.j + c.count == c.step.half())
            asm volatile("" : : "r"(pair.x - c.j), "r"(pair.y - c.j) : "memory");
    }
    bool prefetch_ready(unsigned) const { return true; }
    void wait_ready(unsigned) {}
    bool tw_cached(unsigned) const { return true; }
};

template <class Config> inline DirectPrimitives<Config> DirectPrimitives<Config>::Binding::memory{};
} // namespace ntt
