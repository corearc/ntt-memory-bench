// ntt_kernel.hpp
#pragma once
#ifdef NTT_HOST_HARNESS
#include "host_workload.hpp"
#else
#include "workload.hpp"
#endif
#include "memory_primitives.hpp"

// ---- Phase tags ----
struct PhaseA {};   // half <= V
struct PhaseB {};   // half > V

// ---- Compile-time step stream ----
template <uint32_t N, uint32_t LOGN>
struct StepStream {
    static constexpr uint32_t count() {
        uint32_t n = 0;
        for (uint32_t s = 1; s <= LOGN; ++s) n += N / (1u << s);
        return n;
    }
    static constexpr uint32_t count(unsigned s) { return N >> s; }
    constexpr StepDesc operator[](unsigned i) const { return steps[i]; }
    StepDesc steps[count()];
    constexpr StepStream() : steps{} {
        uint32_t k = 0;
        for (uint32_t s = 1; s <= LOGN; ++s) {
            uint32_t nb = N / (1u << s);
            for (uint32_t b = 0; b < nb; ++b)
                steps[k++] = {(uint16_t)s, (uint16_t)b};
        }
    }
};

template <unsigned Size, unsigned Log>
inline constexpr StepStream<Size, Log> step_stream{};

struct StandaloneConfig {
#ifdef NTT_65536
    static constexpr uint32_t N     = 65536;
    static constexpr uint32_t V     = 64;
    static constexpr uint32_t LOGN  = 16;
    static constexpr uint32_t LIMBS = 1;
#else
    static constexpr uint32_t N     = 1024;
    static constexpr uint32_t V     = 64;
    static constexpr uint32_t LOGN  = 10;
    static constexpr uint32_t LIMBS = 4;
#endif
    static constexpr uint32_t D     = 4;
    static constexpr uint32_t W_MAX = 16;
    static constexpr uint32_t REPS  = 100;
};

// The original harness takes a single Counters& argument. The default binding
// is empty. An experiment binds its memory and observers for just this call.
template <class ConfigT, class Memory>
struct NttKernelImpl {
    using Config = ConfigT;
    static_assert(Config::LOGN >= 1 && Config::LOGN <= 17);
    static_assert(Config::N == (1u << Config::LOGN));

    struct Counters : Memory::Binding {
        uint64_t cycles_total = 0;
        uint64_t cycles_per_stage[Config::LOGN + 1] = {};
        uint64_t prefetch_issued = 0;
        uint64_t prefetch_stalls = 0;
        uint64_t prefetch_stall_cyc = 0;
        uint64_t tw_loads = 0;
        uint64_t tw_loads_hit_buf = 0;
        uint64_t data_loads = 0;
        uint64_t data_stores = 0;
        uint64_t butterflies = 0;
    };

    static constexpr const char* name() { return "ntt"; }
    static constexpr uint32_t steps() {
        return StepStream<Config::N, Config::LOGN>::count();
    }

    static void prologue(Counters& c) {
        auto& m = c.memory;
        m.begin_stage(1);
        if constexpr (Memory::trace) m.report().prologue();
        if constexpr (Memory::global_prefetch) {
            for (uint32_t i = 0; i < m.D && i < steps(); ++i)
                issue(kSteps[0], kSteps[i], true, c);
        }
    }

    static void step(uint32_t i, Counters& c) {
        auto& m = c.memory;
        const StepDesc sd = kSteps[i];
        if (sd.block == 0 && i != 0) m.begin_stage(sd.stage);

        if constexpr (Memory::global_prefetch) {
            if (m.D < steps() - i) issue(sd, kSteps[i + m.D], false, c);
        } else {
            m.step(sd);
        }

        const bool ready = m.prefetch_ready(i);
        if constexpr (Memory::trace) m.report().ready(sd, ready);
        if (!ready) {
            c.prefetch_stalls++;
            uint64_t w0 = now_cycles();
            m.wait_ready(i);
            c.prefetch_stall_cyc += now_cycles() - w0;
        }
        if constexpr (Memory::trace) m.report().exec(sd);
        const uint64_t cs = Memory::time_steps ? now_cycles() : 0;
        if (sd.half() <= m.V) exec<PhaseA>(sd, c);
        else                  exec<PhaseB>(sd, c);
        if constexpr (Memory::time_steps)
            c.cycles_per_stage[sd.stage] += now_cycles() - cs;

        if (sd.block + 1u == kSteps.count(sd.stage)) {
            m.end_stage(sd.stage);
            if constexpr (Memory::trace) m.report().end_stage(sd.stage, c);
        }
    }

    static void epilogue(Counters& c) {
        // All writes are per-step. Only the optional research trace needs closing.
        if constexpr (Memory::trace) c.memory.report().epilogue(c);
    }

    // ---- Report mode: human-readable ----
    static void report(const Counters& c) {
        for (uint32_t s = 1; s <= Config::LOGN; ++s)
            std::printf("  s=%2u : %llu cyc\n", s,
                        (unsigned long long)c.cycles_per_stage[s]);
        std::printf("  traffic tw=%llu(buf %llu) dl=%llu ds=%llu bf=%llu\n",
                    (unsigned long long)c.tw_loads,
                    (unsigned long long)c.tw_loads_hit_buf,
                    (unsigned long long)c.data_loads,
                    (unsigned long long)c.data_stores,
                    (unsigned long long)c.butterflies);
    }

    // ---- Timing mode: fixed-field signature ----
    static void signature(const Counters& c) {
        std::printf("ntt cycles=%llu stalls=%llu stall_cyc=%llu "
                    "tw=%llu buf=%llu dl=%llu ds=%llu bf=%llu\n",
                    (unsigned long long)c.cycles_total,
                    (unsigned long long)c.prefetch_stalls,
                    (unsigned long long)c.prefetch_stall_cyc,
                    (unsigned long long)c.tw_loads,
                    (unsigned long long)c.tw_loads_hit_buf,
                    (unsigned long long)c.data_loads,
                    (unsigned long long)c.data_stores,
                    (unsigned long long)c.butterflies);
    }

private:
    static constexpr auto& kSteps = step_stream<Config::N, Config::LOGN>;

    // One block is one logical pair. Never require the two halves of a
    // large block to fit in registers simultaneously.
    template <typename Phase>
    static void exec(const StepDesc& sd, Counters& c) {
        auto& m = c.memory;
        const unsigned half = sd.half();
        const unsigned lanes = std::is_same_v<Phase, PhaseA> ? half : m.V;
        for (unsigned j = 0; j < half; j += lanes) {
            if constexpr (std::is_same_v<Phase, PhaseB>) {
                if (m.tw_cached(sd.stage)) ++c.tw_loads_hit_buf;
                else ++c.tw_loads;
            }
            butterfly_subvec(m, sd, j, lanes);
            ++c.butterflies;
        }
        c.data_loads += 2;
        c.data_stores += 2;
    }

    template <typename Phase>
    static void issue_one(StepDesc from, StepDesc sd, bool initial, Counters& c) {
        auto& m = c.memory;
        ntt::prefetch_operand_pair(m, from, sd);
        if constexpr (std::is_same_v<Phase, PhaseA>) {
            if (sd.block == 0) ntt::prefetch_stage_twiddle(m, from, sd);
        } else {
            if (!m.tw_cached(sd.stage) && sd.block == 0)
                for (unsigned j = 0; j < sd.half(); j += m.V)
                    ntt::prefetch_twiddle(m, from, sd, j);
        }
        c.prefetch_issued++;
        if constexpr (Memory::trace)
            m.report().issue(from, sd, initial, std::is_same_v<Phase, PhaseA> && sd.block == 0);
    }

    static void issue(StepDesc from, StepDesc sd, bool initial, Counters& c) {
        if (sd.half() <= c.memory.V) issue_one<PhaseA>(from, sd, initial, c);
        else                          issue_one<PhaseB>(from, sd, initial, c);
    }

    static void butterfly_subvec(Memory& m, StepDesc sd, unsigned j, unsigned lanes) {
        const unsigned half = sd.half();
        // CPU cache replay visits one scalar at a time. An explicit
        // register file maps the same logical group to a vector.
        const unsigned count = std::min(lanes, m.width);
        for (unsigned offset = j; offset < j + lanes; offset += count) {
            const unsigned lo = 2 * half * sd.block + offset;
            Chunk chunk{sd, offset, count, lo, lo + half, half + offset};
            auto pair = m.load_pair(chunk);
            butterfly_masked(pair, count, m.tables.q, m.tables.q_inv);
            m.store_pair(chunk, pair);
        }
    }

    // The single forward DIT butterfly, shared by every memory implementation.
    static inline void butterfly_masked(Operands pair, uint32_t count, uint64_t q, uint64_t q_inv) {
        for (uint32_t j = 0; j < count; ++j) {
            const uint64_t x = pair.x[j], y = pair.y[j];
            uint64_t v;
            if constexpr (ntt::montgomery) {
                v = ntt::montgomery_mul(y, pair.w[j], q, q_inv);
            } else {
                const unsigned k = j * ntt::tw_stride;
                const uint64_t t = (__uint128_t(y) * pair.ratio[k]) >> 64;
                v = y * pair.w[k] - t * q;
                if (v >= q) v -= q;
            }
            pair.x[j] = x + v >= q ? x + v - q : x + v;
            pair.y[j] = x < v ? x + q - v : x - v;
        }
    }
};

struct NttKernel : NttKernelImpl<StandaloneConfig, ntt::DirectPrimitives<StandaloneConfig>> {
    static uint64_t* coefficients() { return Counters::memory.coeff.data(); }
};
