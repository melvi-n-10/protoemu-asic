# ProtoEmu: a programmable protocol emulator ASIC

Entry for the Jane Street Protocol Emulator ASIC competition (Tiny Tapeout, IHP 130 nm CMOS5L, 8x4 tiles).
Firmware-programmable pin engines that bit-bang UART, SPI, I2C and protocols the chip was never designed for.

**Status:** M4: 2 programmable engines on the chip with an SPI host link; UART (TX and RX at once), SPI and I2C examples pass through the real top level. Docs: `docs/isa.md`, `docs/host_interface.md`, `docs/architecture.md`.

## Quick start (WSL2)

```bash
bash scripts/setup_wsl.sh          # one time
source ~/venvs/tt/bin/activate
cd test && make -B                 # RTL tests (cocotb + Icarus)
cd .. && bash scripts/area.sh      # rough cell count (budget ~32K)
python -m pytest -q sw model       # assembler + reference model tests
(cd test/engine && python -m pytest -q -s test_runner.py)   # engine RTL vs model, every cycle
python sw/pe_asm.py sw/examples/uart_tx.pe   # assemble a program
```

The full ASIC flow (synthesis, place and route, timing, precheck, gate-level test) runs on GitHub Actions on every push.

---

![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

# Tiny Tapeout Verilog Project Template

- [Read the documentation for project](docs/info.md)

## What is Tiny Tapeout?

Tiny Tapeout is an educational project that aims to make it easier and cheaper than ever to get your digital and analog designs manufactured on a real chip.

To learn more and get started, visit https://tinytapeout.com.

## Set up your Verilog project

1. Add your Verilog files to the `src` folder.
2. Edit the [info.yaml](info.yaml) and update information about your project, paying special attention to the `source_files` and `top_module` properties. If you are upgrading an existing Tiny Tapeout project, check out our [online info.yaml migration tool](https://tinytapeout.github.io/tt-yaml-upgrade-tool/).
3. Edit [docs/info.md](docs/info.md) and add a description of your project.
4. Adapt the testbench to your design. See [test/README.md](test/README.md) for more information.

The GitHub action will automatically build the ASIC files using [LibreLane](https://www.zerotoasiccourse.com/terminology/librelane/).

## Enable GitHub actions to build the results page

- [Enabling GitHub Pages](https://tinytapeout.com/faq/#my-github-action-is-failing-on-the-pages-part)

## Resources

- [FAQ](https://tinytapeout.com/faq/)
- [Digital design lessons](https://tinytapeout.com/digital_design/)
- [Learn how semiconductors work](https://tinytapeout.com/siliwiz/)
- [Join the community](https://tinytapeout.com/discord)
- [Build your design locally](https://www.tinytapeout.com/guides/local-hardening/)

## What next?

- [Submit your design to the next shuttle](https://app.tinytapeout.com/).
- Edit [this README](README.md) and explain your design, how it works, and how to test it.
- Share your project on your social network of choice:
  - LinkedIn [#tinytapeout](https://www.linkedin.com/search/results/content/?keywords=%23tinytapeout) [@TinyTapeout](https://www.linkedin.com/company/100708654/)
  - Mastodon [#tinytapeout](https://chaos.social/tags/tinytapeout) [@matthewvenn](https://chaos.social/@matthewvenn)
  - X (formerly Twitter) [#tinytapeout](https://twitter.com/hashtag/tinytapeout) [@tinytapeout](https://twitter.com/tinytapeout)
  - Bluesky [@tinytapeout.com](https://bsky.app/profile/tinytapeout.com)
