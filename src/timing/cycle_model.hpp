#pragma once
#include "compute_timing.hpp"
#include "scoreboard.hpp"
#include "vrf_timing.hpp"
#include <fstream>
#include <string_view>

namespace ntt::timing {
struct Config {
    bool serial;
    HbmConfig hbm;
    PortConfig read, write;
    Word port_bytes;
    ComputeConfig compute;

    explicit Config(std::istream &in) {
        if (!(in >> serial >> hbm.load >> hbm.store >> hbm.bandwidth >> hbm.outstanding
              >> read.latency >> read.count >> read.ii >> write.latency >> write.count
              >> write.ii >> port_bytes >> compute.lanes >> compute.mul >> compute.add
              >> compute.sub >> compute.ii))
            throw std::invalid_argument("incomplete cycle parameters");
        for (Word v : {hbm.load, hbm.store, hbm.bandwidth, hbm.outstanding, read.latency,
                       read.count, read.ii, write.latency, write.count, write.ii, port_bytes,
                       compute.lanes, compute.mul, compute.add, compute.sub, compute.ii})
            if (!v || v > (1u << 24))
                throw std::invalid_argument("invalid cycle parameter");
        if (read.count > 256 || write.count > 256)
            throw std::invalid_argument("too many VRF ports");
    }
};

// Merge intervals before counting busy cycles. Pipeline occupancy can overlap
// both another pipeline stage and other requests on the same resource.
inline Word merge(std::vector<Span> &spans) {
    std::sort(spans.begin(), spans.end(), [](Span a, Span b) { return a.issue < b.issue; });
    std::size_t n = 0;
    for (auto s : spans) {
        if (n && spans[n - 1].ready >= s.issue)
            spans[n - 1].ready = std::max(spans[n - 1].ready, s.ready);
        else
            spans[n++] = s;
    }
    spans.resize(n);
    Word total = 0;
    for (auto s : spans)
        total += s.ready - s.issue;
    return total;
}

inline Word overlap(const std::vector<Span> &a, const std::vector<Span> &b) {
    Word total = 0;
    for (std::size_t i = 0, j = 0; i < a.size() && j < b.size();) {
        Word start = std::max(a[i].issue, b[j].issue), end = std::min(a[i].ready, b[j].ready);
        if (end > start)
            total += end - start;
        if (a[i].ready < b[j].ready)
            ++i;
        else
            ++j;
    }
    return total;
}

class CycleModel {
    struct Event {
        Word number, allocation, load, address;
        StepDesc step;
        unsigned j, r, object, index, words, butterflies;
        std::string_view op;
        Span time{vrf::none, 0};
        Word first_use = vrf::none;
        void include(Span s) {
            time.issue = std::min(time.issue, s.issue);
            time.ready = std::max(time.ready, s.ready);
        }
    };
    Config cfg;
    Word limit, start = 0, dispatch = 0, finish = 0, last_store = 0;
    Word hbm_wait = 0, store_wait = 0, read_wait = 0, compute_wait = 0, write_wait = 0;
    HbmTiming hbm;
    Ports read, write;
    ComputeTiming compute;
    Scoreboard board;
    // The observer retains only one chunk plus the requested trace prefix
    // for this stage. Full statistics do not depend on the trace limit.
    std::array<Event, 6> chunk{};
    unsigned used = 0;
    std::vector<Event> trace;
    std::ofstream stages, timeline, groups;

    void record(const Event &e) {
        if (e.number < limit)
            trace.push_back(e);
    }

    void execute(Word id) {
        // The Montgomery stream always emits W, X, Y, butterfly, X', Y'.
        auto &bf = chunk[3];
        if (bf.op != "COMPUTE" || !bf.butterflies)
            throw std::logic_error("invalid compute event");
        for (unsigned k : {0u, 1u, 2u, 4u, 5u})
            if (chunk[k].op != (k < 3 ? "VRF_READ" : "VRF_WRITE") ||
                chunk[k].words != bf.butterflies)
                throw std::logic_error("invalid Montgomery operand group");

        for (unsigned offset = 0; offset < bf.butterflies; offset += cfg.compute.lanes) {
            unsigned count = std::min<Word>(cfg.compute.lanes, bf.butterflies - offset);
            Word data = dispatch;
            for (unsigned k : {0u, 1u, 2u}) {
                auto &e = chunk[k];
                data = std::max(data, board.ready(e.r, e.allocation, e.object, e.index + offset, count));
            }
            hbm_wait += data - dispatch;
            Word operands = data, first_read = vrf::none;
            for (unsigned k : {0u, 1u, 2u}) {
                auto &e = chunk[k];
                auto s = read.access(cfg.serial ? operands : data, count * 8, cfg.serial);
                first_read = std::min(first_read, s.issue);
                e.include(s);
                board.use(e.r, s.ready);
                operands = std::max(operands, s.ready);
            }
            // In order, no lookahead: the next group can dispatch only after
            // all read beats of this group have issued. Execution is buffered.
            dispatch = operands - cfg.read.latency + 1;
            if (!cfg.serial)
                read_wait += dispatch - data - 1;
            auto result = compute.issue(operands);
            bf.include(result);
            compute_wait += result.issue - operands;
            Word done = result.ready, first_write = vrf::none;
            for (unsigned k : {4u, 5u}) {
                auto &e = chunk[k];
                auto s = write.access(cfg.serial ? done : result.ready, count * 8, cfg.serial);
                first_write = std::min(first_write, s.issue);
                e.include(s);
                board.write(e.r, e.index + offset, count, s.ready);
                done = std::max(done, s.ready);
            }
            if (cfg.serial)
                dispatch = done;
            else
                write_wait += done - result.ready - cfg.write.latency;
            finish = std::max(finish, done);
            if (bf.number < limit)
                groups << bf.number << ',' << id << ',' << bf.step.stage - 1 << ','
                       << bf.step.block << ',' << bf.step.i(N) << ',' << bf.j + offset << ','
                       << count << ',' << first_read << ',' << operands << ',' << result.issue
                       << ',' << result.ready << ',' << first_write << ',' << done << '\n';
        }
        for (auto &e : chunk) {
            if (e.op == "VRF_READ" && !trace.empty() && e.load >= trace.front().number &&
                e.load < limit) {
                auto &load = trace.at(e.load - trace.front().number);
                load.first_use = std::min(load.first_use, e.time.issue);
            }
            record(e);
        }
        used = 0;
    }

public:
    CycleModel(std::istream &in, unsigned width, Word trace_limit, unsigned capacity)
        : cfg(in), limit(trace_limit), hbm(cfg.hbm, width * 8),
          read(cfg.read, cfg.port_bytes), write(cfg.write, cfg.port_bytes), compute(cfg.compute),
          board(capacity) {
        stages.exceptions(std::ios::badbit | std::ios::failbit);
        stages.open("stage_cycles.csv");
        stages << "ntt,stage,start_cycle,end_cycle,total_cycles,drain_cycles,groups,butterflies,"
                  "memory_stall_cycles,store_wait_cycles,read_port_stall_cycles,compute_queue_cycles,write_queue_cycles,"
                  "compute_busy_cycles,vrf_busy_cycles,hbm_busy_cycles,hbm_inflight_cycles,"
                  "overlap_cycles,inflight_overlap_cycles,vrf_compute_overlap_cycles,peak_outstanding\n";
        if (limit) {
            timeline.exceptions(std::ios::badbit | std::ios::failbit);
            timeline.open("memory_timeline.csv");
            timeline << "event,ntt,stage,block,step,j,op,object,vr,allocation,address_B,bytes,"
                        "butterflies,issue_cycle,ready_cycle,first_use_cycle\n";
            groups.exceptions(std::ios::badbit | std::ios::failbit);
            groups.open("group_timeline.csv");
            groups << "compute_event,ntt,stage,block,step,j,butterflies,read_issue,read_ready,"
                      "compute_issue,compute_ready,write_issue,write_ready\n";
        }
    }

    void event(Word number, Word id, StepDesc sd, unsigned j, std::string_view op, unsigned r,
               const vrf::Register *reg, Word address, unsigned index, unsigned words, unsigned bf) {
        Event e{number, reg ? reg->allocation : vrf::none, reg ? reg->load : vrf::none,
                address, sd, j, r, reg ? reg->object : object_count, index, words, bf, op};
        if (op == "VRF_READ" || op == "COMPUTE" || op == "VRF_WRITE") {
            chunk.at(used++) = e;
            if (used == chunk.size())
                execute(id);
            return;
        }
        if (used)
            throw std::logic_error("interrupted compute group");
        Word front = dispatch;
        if (op == "ALLOC") {
            Word t = board.allocate(r, number, front);
            e.time = {t, t};
        } else if (op == "LOAD" || op == "STORE") {
            bool store = op == "STORE";
            e.time = hbm.request(std::max(front, board.last(r)), store);
            if (store) {
                // The write buffer owns the vector from issue until completion.
                last_store = e.time.issue;
                board.use(r, last_store);
                // Waiting to hand off a result (including the arithmetic tail)
                // is distinct from waiting for the next demand load.
                store_wait += (cfg.serial ? e.time.ready : e.time.issue) - dispatch;
                dispatch = e.time.issue;
            } else {
                board.load(r, e.time.ready);
                // Reserve the free register just in time at request admission.
                if (!trace.empty() && trace.back().number == e.allocation)
                    trace.back().time = {e.time.issue, e.time.issue};
            }
            if (cfg.serial) {
                if (!store)
                    hbm_wait += e.time.ready - dispatch;
                dispatch = e.time.ready;
            }
            finish = std::max(finish, e.time.ready);
        } else if (op == "RELEASE") {
            Word t = board.release(r, front);
            e.time = {t, t};
        } else {
            throw std::logic_error("cycle model accepts baseline events only");
        }
        record(e);
    }

    void end_stage(Word id, unsigned stage, Word butterflies) {
        if (used || finish <= start || last_store < start)
            throw std::logic_error("incomplete cycle stage");
        for (const auto &e : trace) {
            timeline << e.number << ',' << id << ',' << stage << ',' << e.step.block << ','
                     << e.step.i(N) << ',' << e.j << ',' << e.op << ',';
            if (e.object != object_count)
                timeline << names[e.object] << ',' << e.r << ',' << e.allocation << ',' << e.address;
            else
                timeline << ",,,";
            timeline << ',' << e.words * 8 << ',' << e.butterflies << ',' << e.time.issue << ','
                     << e.time.ready << ',';
            if (e.first_use != vrf::none)
                timeline << e.first_use;
            timeline << '\n';
        }
        trace.clear();
        Word group_count = compute.busy.size();
        read.busy.insert(read.busy.end(), write.busy.begin(), write.busy.end());
        Word arithmetic = merge(compute.busy), ports = merge(read.busy);
        Word bus = merge(hbm.bus), flights = merge(hbm.flights);
        if (cfg.serial)
            store_wait -= finish - last_store; // reported separately as drain
        stages << id << ',' << stage << ',' << start << ',' << finish << ',' << finish - start
               << ',' << finish - last_store << ',' << group_count << ',' << butterflies << ','
               << hbm_wait << ',' << store_wait << ',' << read_wait << ',' << compute_wait << ',' << write_wait << ','
               << arithmetic << ',' << ports << ',' << bus << ',' << flights << ','
               << overlap(compute.busy, hbm.bus) << ',' << overlap(compute.busy, hbm.flights)
               << ',' << overlap(compute.busy, read.busy) << ',' << hbm.peak << '\n';
        // A stage barrier drains every store, including writes to addresses
        // about to be reloaded. Packed root allocations can survive a barrier.
        start = dispatch = finish;
        read.busy.clear();
        write.busy.clear();
        compute.busy.clear();
        hbm.bus.clear();
        hbm.flights.clear();
        hbm.peak = hbm_wait = store_wait = read_wait = compute_wait = write_wait = 0;
    }
    void close() {
        stages.close();
        if (limit) {
            timeline.close();
            groups.close();
        }
    }
};
} // namespace ntt::timing
