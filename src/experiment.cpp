#include "statistics/replay.hpp"
#include "schedule/residency.hpp"
#include "memory/vrf.hpp"
#include <atomic>
#ifdef __APPLE__
#include <os/signpost.h>
#endif

namespace ntt {
void replay_explicit(const Config &cfg, std::istream &in, Version v) {
    unsigned capacity, temp;
    Word limit;
    unsigned V = cfg.policy.V;
    const unsigned minimum = (V >= N ? 1u : 2u) + (interleaved && V >= 2 ? 1u : tw_words);
    if (!(in >> capacity >> temp >> limit) || temp >= capacity || capacity > 1048576 ||
        (cfg.policy.cross && !cfg.policy.global_prefetch) ||
        capacity - temp < minimum)
        throw std::invalid_argument("invalid VRF capacity, temporary reservation or prefetch");
    vrf::Output out(std::cout, limit, v != Version::A);
    std::unique_ptr<timing::CycleModel> cycles;
    unsigned enabled = 0;
    if (in >> enabled && enabled) {
        if (!montgomery || v != Version::A || cfg.policy.D || enabled != 1)
            throw std::invalid_argument("cycles require Montgomery baseline");
        unsigned slots = std::min(capacity, temp + logical_objects * ((N + V - 1) / V));
        cycles = std::make_unique<timing::CycleModel>(in, V, limit, slots);
    }
    auto p = policy_for(cfg, v);
    ScheduleReport schedule_report(p.global_prefetch && v == Version::B1, limit, V);
    Word stride = Word((N + V - 1) / V) * V * sizeof(Word);
    Word table_stride = interleaved ? Word((2 * N + V - 1) / V) * V * sizeof(Word) : tw_words * stride;
    Rns::replay(cfg, [&](Word id, Poly &a, const Limb &m) {
        auto regions = bind_regions(a, m, (id % cfg.count()) * stride,
                                    cfg.count() * stride + (id % cfg.LIMBS) * table_stride, stride);
        MemoryModel<vrf::VRF> memory(out, V, id, regions, capacity, temp, cycles.get());
        auto report = [&](unsigned s, const vrf::Counters &stats, const char *policy) {
            out.stage(cfg, id, {s, 0}, V, memory.occupancy(), stats, policy);
            if (cycles)
                cycles->end_stage(id, s - 1, stats.butterflies);
        };
        // An AoS vector holds V/2 complete twiddles. The StepStream and
        // prefetch policy still use V, only the physical chunk is smaller.
        const unsigned width = std::max(1u, V / tw_stride);
        Rns::run_one<true>(Residency{memory, V, capacity - temp, report}, m, width, v, p, nullptr,
                           &schedule_report);
        memory.finish();
    });
    schedule_report.close();
    if (cycles)
        cycles->close();
    out.close();
}

void check(const Config &cfg, bool dump) {
    auto input_poly = std::make_unique<Poly>(), actual = std::make_unique<Poly>(),
         expected = std::make_unique<Poly>();
    ExperimentSink<RunMode::Timing> hooks;
    for (unsigned l = 0; l < cfg.LIMBS; ++l) {
        const auto &m = cfg.limb(l);
        for (unsigned trial = 0; trial < 4; ++trial) {
            cfg.fill(*input_poly, l);
            if (trial == 1)
                input_poly->fill(0);
            if (trial == 2) {
                input_poly->fill(0);
                input_poly->back() = 1;
            }
            if (trial == 3)
                input_poly->fill(m.q - 1);
            *expected = *input_poly;
            reference(*expected, m);
            for (Version v : {Version::A, Version::B0, Version::B1}) {
                *actual = *input_poly;
                Rns::run_one(*actual, m, v, policy_for(cfg, v), hooks);
                verify(*actual, *expected, l);
                if (dump && !trial && !l && v == Version::A)
                    for (auto x : *actual)
                        for (int k = 0; k < 8; ++k)
                            std::cout.put(char((x >> (k * 8)) & 255));
            }
        }
    }
    if (!dump)
        std::cout << "verified A/B0/B1 on " << cfg.LIMBS << " limb(s), 4 inputs each\n";
}

class Bench {
    const Config &cfg;
    std::vector<Poly> original, a, expected;
    std::vector<Word> sweep;
    unsigned REPS;
    ExperimentSink<RunMode::Timing> hooks;

public:
    Bench(const Config &config, unsigned mib, unsigned repeat)
        : cfg(config), original(cfg.count()), a(cfg.count()), expected(cfg.count()),
          sweep(std::size_t(mib) * 1024 * 1024 / 8, 1), REPS(repeat) {
        for (std::size_t i = 0; i < a.size(); ++i)
            cfg.fill(original[i], i);
    }

    void oracle() {
        expected = original;
        for (std::size_t t = 0; t < a.size(); ++t)
            for (unsigned j = 0; j < REPS; ++j)
                reference(expected[t], cfg.limb(t));
    }

    template <RunMode mode> void sample(Version v, const char *name, unsigned round, bool first) {
        auto p = policy_for(cfg, v);
        ExperimentSink<mode> sink;
        std::vector<Stamps> times;
        if constexpr (mode == RunMode::Stage)
            times.resize(REPS * a.size());
        a = original;
        if (sweep.empty()) {
            Rns::run(cfg, a, v, p, REPS, hooks, times);
            a = original;
        } else {
            const volatile Word *data = sweep.data();
            for (std::size_t i = 0; i < sweep.size(); i += 8)
                (void)data[i];
        }
        std::atomic_signal_fence(std::memory_order_seq_cst);
        auto start = Clock::now();
        Rns::run(cfg, a, v, p, REPS, sink, times);
        auto end = Clock::now();
        std::atomic_signal_fence(std::memory_order_seq_cst);
        if (first)
            oracle();
        for (std::size_t i = 0; i < a.size(); ++i)
            verify(a[i], expected[i], i);
        sink.signature(round, name, REPS, times, ns(start, end));
    }
#ifdef __APPLE__
    void profile(unsigned rounds, bool pipeline) {
        os_log_t log = os_log_create("ntt.harness", OS_LOG_CATEGORY_POINTS_OF_INTEREST);
        auto tag = os_signpost_id_generate(log);
        oracle();
        std::vector<Stamps> unused;
        for (unsigned r = 0; r < rounds; ++r)
            for (unsigned j = 0; j < 2; ++j) {
                bool b = (j ^ (r & 1)) != 0;
                Version v = b && pipeline ? Version::B1 : Version::A;
                auto p = policy_for(cfg, v);
                a = original;
                Rns::run(cfg, a, v, p, REPS, hooks, unused);
                a = original;
                if (b)
                    os_signpost_interval_begin(log, tag, "NTT_B");
                else
                    os_signpost_interval_begin(log, tag, "NTT_A");
                Rns::run(cfg, a, v, p, REPS, hooks, unused);
                if (b)
                    os_signpost_interval_end(log, tag, "NTT_B");
                else
                    os_signpost_interval_end(log, tag, "NTT_A");
                for (std::size_t i = 0; i < a.size(); ++i)
                    verify(a[i], expected[i], i);
            }
        std::cout << "profile verified\n";
    }
#endif
};

void measure(const Config &cfg, const std::string &action, std::istream &in) {
    unsigned mib, REPS, rounds, mask;
    int slot;
    if (!(in >> mib >> REPS >> rounds >> mask >> slot) || !REPS || !rounds || mib > 1024 ||
        slot > 3)
        throw std::invalid_argument("invalid timing options");
    Bench b(cfg, mib, REPS);
#ifdef __APPLE__
    if (action == "profile")
        return b.profile(rounds, mask == 15);
#endif
    bool first = slot >= 0;
    if (!first)
        b.oracle();
    const Version versions[] = {Version::A, Version::A, Version::B0, Version::B1};
    const char *names[] = {"A", "AA", "B0", "B1"};
    // Reverse each successive round to balance order. Python starts one process
    // per slot in first mode, so reference work only happens after the timed call.
    for (unsigned r = 0; r < rounds; ++r)
        for (unsigned j = 0; j < 4; ++j) {
            unsigned k = (r & 1) ? 3 - j : j;
            if (!(mask & (1u << k)) || (first && int(k) != slot))
                continue;
            if (action == "stage")
                b.sample<RunMode::Stage>(versions[k], names[k], r, first);
            else
                b.sample<RunMode::Timing>(versions[k], names[k], r, first);
        }
}
} // namespace ntt

int workload_main(int argc, char **argv) {
    using namespace ntt;
    if (argc < 2)
        throw std::invalid_argument("use python3 run.py");
    std::string action(argv[1]);
    std::ifstream params;
    if (action == "profile" && argc == 3)
        params.open(argv[2]);
    std::istream &in = params.is_open() ? params : std::cin;
    const Config cfg(in);
    if (action == "check" || action == "dense")
        check(cfg, action == "dense");
    else if (action == "replay" && (argc == 3 || argc == 4)) {
        std::string name(argv[2]);
        if (name != "A" && name != "B0" && name != "B1")
            throw std::invalid_argument("unknown version");
        Version v = name == "A" ? Version::A : name == "B0" ? Version::B0 : Version::B1;
        if (argc == 3) {
            ExperimentSink<RunMode::Report> monitor(cfg, in);
            monitor.execute(v);
            monitor.report(std::cout);
        } else if (std::string(argv[3]) == "explicit") {
            replay_explicit(cfg, in, v);
        } else
            throw std::invalid_argument("unknown memory model");
    } else if (action == "time" || action == "stage"
#ifdef __APPLE__
               || action == "profile"
#endif
    )
        measure(cfg, action, in);
    else
        throw std::invalid_argument("unknown mode");
    return 0;
}

int main(int argc, char **argv) try {
    return workload_main(argc, argv);
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
