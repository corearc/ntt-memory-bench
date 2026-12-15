#pragma once
#include "config.hpp"

namespace ntt {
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
