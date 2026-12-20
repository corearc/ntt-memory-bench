#include "rns.hpp"

int main(int argc, char **argv) try {
    if (argc != 2)
        throw std::invalid_argument("use python3 run.py");
    const std::string action(argv[1]);
    const ntt::Config cfg(std::cin);
    if (action == "check" || action == "dense") {
        ntt::vrf::Output silent;
        ntt::replay(cfg, silent, nullptr, action == "check", action == "dense" ? &std::cout : nullptr);
        if (action == "check")
            std::cout << "verified Montgomery DIT on " << cfg.LIMBS << " limb(s), 4 inputs each\n";
        return 0;
    }
    if (action != "replay")
        throw std::invalid_argument("unknown action");
    std::unique_ptr<ntt::timing::CycleModel> cycles;
    if (cfg.simulate)
        cycles = std::make_unique<ntt::timing::CycleModel>(std::cin, cfg.V, cfg.trace, cfg.slots());
    ntt::vrf::Output out(std::cout, cfg.trace);
    ntt::replay(cfg, out, cycles.get());
    if (cycles)
        cycles->close();
    out.close();
    return 0;
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
