#pragma once
#include <algorithm>
#include <array>
#include <cstdint>
#include <stdexcept>
#include <vector>

namespace ntt {
using Word = std::uint64_t;
using Wide = __uint128_t;
#ifndef LOG_POINTS
#define LOG_POINTS 16
#endif
inline constexpr unsigned LOGN = LOG_POINTS;
static_assert(LOGN >= 1 && LOGN <= 17);
inline constexpr unsigned N = 1u << LOGN;
inline constexpr std::size_t bytes = N * sizeof(Word);
using Poly = std::array<Word, N>;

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

// One read-only table pair per modulus, reused across components and batches.
struct alignas(128) Limb {
    Word q, psi;
    alignas(128) Poly root, shoup;
    Limb(Word modulus, Word generator) : q(modulus), psi(generator) {
        if (q < 3 || q >= (Word(1) << 62) || q % (2 * N) != 1 || power(psi, N, q) != q - 1)
            throw std::invalid_argument("invalid NTT modulus or root");
        // Natural frequency order. Fold the negacyclic twist into the DIT roots.
        root[0] = 1;
        for (unsigned half = 1; half < N; half *= 2) {
            Word w = power(psi, N / (2 * half), q);
            Word omega = Wide(w) * w % q;
            for (unsigned j = 0; j < half; ++j) {
                root[half + j] = w;
                w = Wide(w) * omega % q;
            }
        }
        for (unsigned k = 0; k < N; ++k)
            shoup[k] = (Wide(root[k]) << 64) / q;
    }
};

// Shared arithmetic. Both memory backends supply their own operand locations.
[[gnu::always_inline]] inline void shoup_butterfly(Word &x, Word &y, Word w, Word ratio, Word q) {
    Word t = Wide(y) * ratio >> 64;
    Word v = y * w - t * q;
    if (v >= q)
        v -= q;
    Word sum = x + v, diff = x - v;
    if (sum >= q)
        sum -= q;
    if (x < v)
        diff += q;
    x = sum;
    y = diff;
}

inline void bit_reverse(Poly &a) {
    for (unsigned i = 1, j = 0; i < N; ++i) {
        unsigned bit = N >> 1;
        while (j & bit) {
            j ^= bit;
            bit >>= 1;
        }
        j ^= bit;
        if (i < j)
            std::swap(a[i], a[j]);
    }
}

inline void input(Poly &a, Word state, Word q) {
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
    bit_reverse(a); // Prepared before measurement.
}

// Independent oracle: twist, then cyclic decimation in frequency.
// Adapt its natural input and bit-reversed output to the DIT interface.
inline void reference(Poly &a, const Limb &m) {
    bit_reverse(a);
    const Word q = m.q;
    Word twist = 1;
    for (Word &x : a) {
        x = Wide(x) * twist % q;
        twist = Wide(twist) * m.psi % q;
    }
    for (unsigned len = N; len >= 2; len /= 2) {
        Word omega = power(m.psi, 2 * N / len, q);
        for (unsigned start = 0; start < N; start += len) {
            Word w = 1;
            for (unsigned i = start; i < start + len / 2; ++i) {
                Word u = a[i], v = a[i + len / 2];
                a[i] = (u + v) % q;
                a[i + len / 2] = Wide(u + q - v) * w % q;
                w = Wide(w) * omega % q;
            }
        }
    }
    bit_reverse(a);
}
} // namespace ntt
