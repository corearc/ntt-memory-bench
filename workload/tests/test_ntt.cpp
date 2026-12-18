#include "../ntt_kernel.hpp"
#include <algorithm>
#include <array>
#include <cstdlib>

namespace {
using C = NttKernel::Config;
using Counters = NttKernel::Counters;
using Poly = std::array<uint64_t, C::N>;
constexpr uint64_t q = 1152921504577486849ULL;

void check(bool ok, const char* what) {
    if (!ok) {
        std::fprintf(stderr, "N=%u: %s\n", C::N, what);
        std::exit(1);
    }
}

uint64_t mul(uint64_t x, uint64_t y) { return __uint128_t(x) * y % q; }

void check_montgomery() {
    static_assert(sizeof(ntt::LimbTables<C::N>::words) == ntt::tw_words * C::N * sizeof(uint64_t));
    for (uint64_t p : std::array<uint64_t, 4>{17, 97, q, (uint64_t(1) << 62) - 1}) {
        const uint64_t inv = ntt::inverse_mod_2_64(p);
        check(p * inv == 1, "wrong inverse modulo 2^64");
        const std::array<uint64_t, 5> values{0, 1, p / 2, p - 2, p - 1};
        for (uint64_t w : values) {
            const uint64_t encoded = (__uint128_t(w) << 64) % p;
            for (uint64_t y : values)
                check(ntt::montgomery_mul(y, encoded, p, inv) == __uint128_t(y) * w % p,
                      "wrong Montgomery product");
        }
    }
}

uint64_t power(uint64_t x, uint32_t n) {
    if (!n) return 1;
    uint64_t t = power(mul(x, x), n / 2);
    return n & 1 ? mul(t, x) : t;
}

void reverse_bits(Poly& a) {
    for (uint32_t i = 1, j = 0; i < C::N; ++i) {
        uint32_t bit = C::N / 2;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) std::swap(a[i], a[j]);
    }
}

// Independent negacyclic oracle: explicit twist, cyclic DIF, ordinary modular products.
void reference(Poly& a) {
    const uint64_t psi = power(787073698427430429ULL, 65536 / C::N);
    check(power(psi, C::N) == q - 1, "invalid primitive root");
    reverse_bits(a);
    uint64_t twist = 1;
    for (auto& x : a) {
        x = mul(x, twist);
        twist = mul(twist, psi);
    }
    for (uint32_t len = C::N; len >= 2; len >>= 1) {
        uint64_t omega = power(psi, 2 * C::N / len);
        for (uint32_t b = 0; b < C::N; b += len) {
            uint64_t w = 1;
            for (uint32_t i = b; i < b + len / 2; ++i) {
                uint64_t x = a[i], y = a[i + len / 2];
                a[i] = (x + y) % q;
                a[i + len / 2] = mul(x + q - y, w);
                w = mul(w, omega);
            }
        }
    }
    reverse_bits(a);
}

void check_counters(const Counters& c, uint64_t reps) {
    constexpr uint64_t steps = C::N - 1;
    uint64_t groups = 0, hits = 0;
    for (uint32_t half = 1; half < C::N; half *= 2) {
        if (half <= C::V) groups += C::N / (2 * half);
        else hits += C::N / (2 * C::V);
    }
    check(c.prefetch_issued == steps * reps, "issue count");
    check(!c.prefetch_stalls && !c.prefetch_stall_cyc, "ready stub");
    check(c.data_loads == 2 * steps * reps && c.data_stores == c.data_loads, "pair count");
    check(!c.tw_loads && c.tw_loads_hit_buf == hits * reps, "twiddle buffer count");
    check(c.butterflies == (groups + hits) * reps, "vector group count");
    check(c.cycles_total > 0 && c.cycles_per_stage[0] == 0, "total timing or stage numbering");
}

// Check the initial fill, lookahead, tail and empty drain without changing the harness.
void check_schedule() {
    static constexpr StepStream<C::N, C::LOGN> stream{};
    static_assert(NttKernel::steps() == C::N - 1);
    Counters c{};
    NttKernel::prologue(c);
    check(c.prefetch_issued == C::D && c.data_loads == 0, "prologue");
    uint32_t i = 0;
    for (uint32_t s = 1; s <= C::LOGN; ++s) {
        for (uint32_t b = 0; b < (C::N >> s); ++b, ++i) {
            check(stream.steps[i].stage == s && stream.steps[i].block == b, "step order");
            NttKernel::step(i, c);
            check(c.prefetch_issued == std::min(C::N - 1, i + C::D + 1), "lookahead");
            check(c.data_loads == 2 * (i + 1) && c.data_stores == c.data_loads, "step traffic");
        }
    }
    NttKernel::epilogue(c);
    check(c.prefetch_issued == C::N - 1 && c.data_stores == 2 * (C::N - 1), "epilogue");
}
} // namespace

int main() {
    check_montgomery();
    static Poly initial, expected;
    uint64_t* a = NttKernel::coefficients();
    std::copy_n(a, C::N, initial.begin());
    check_schedule();
    for (unsigned trial = 0; trial < 4; ++trial) {
        expected = initial;
        if (trial == 1) expected.fill(0);
        if (trial == 2) { expected.fill(0); expected.back() = 1; }
        if (trial == 3) expected.fill(q - 1);
        std::copy(expected.begin(), expected.end(), a);
        Counters c{};
        // The benchmark reuses the same in-place storage on successive calls.
        const unsigned rounds = trial == 0 ? C::REPS : 1;
        for (unsigned r = 1; r <= rounds; ++r) {
            Workload<NttKernel, Mode::Timing>::run_one(c);
            reference(expected);
            check_counters(c, r);
            check(std::equal(expected.begin(), expected.end(), a), "wrong NTT output");
        }
    }
    std::printf("N=%u: schedule, counters and all coefficients verified (%u + 3 runs)\n",
                C::N, C::REPS);
}
