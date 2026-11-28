# Inferd Control

[简体中文](README.zh-CN.md)

Inferd Control is an independent SwiftUI menu-bar app for [inferd](https://github.com/Incept5-AI/inferd), the Apple Silicon inference engine. The current interface is in Simplified Chinese.

- Watch aggregate Prefill and Decode in the menu bar. The popover shows per-request progress, timings, and recent results.
- See which images are being encoded, how many embeddings were reused, and how much memory the vision and KV caches use.
- Run multiple checkpoints on separate localhost ports, with independent context, concurrency, decoding and cache settings.
- Optionally sync the local model list to an existing Zcode provider. Other clients can use the localhost OpenAI-compatible endpoint directly.

## Version 1.1.5

The default two-line readout uses a narrower, fixed-width menu item. Hold Command and drag the status item to reorder it in the macOS menu bar. The app displays the live Prefill and Decode rates when available and can show recent averages between requests. Prefill, SSD cache and sampling controls are visible directly in **模型与设置**.

## Install

Requires an Apple Silicon Mac, the Swift compiler from Xcode or Command Line Tools, and the upstream **inferd v0.4.5** build for the installed macOS. See the [upstream release](https://github.com/Incept5-AI/inferd/releases/tag/v0.4.5) for supported macOS versions, assets, verified checksums, and source-build instructions.

1. Verify and extract the upstream release into `~/.local/opt`. For a source build, use the upstream `engine/tools/package.sh 0.4.5` from tag `v0.4.5` and extract its archive there. The result should contain `~/.local/opt/inferd-0.4.5/build/BUILD-INFO` and `run.sh`.
2. From that upstream directory, run `zsh install.sh --model 27b` to install its Python environment and model, or run `zsh install.sh` and pick a compatible checkpoint already on the Mac. Install a `torchvision` build compatible with the environment's PyTorch if the chosen image processor requires it.
3. From **this repository**, build the optional engine patches and the app.

```zsh
curl -fL https://github.com/Incept5-AI/inferd/archive/1d4f0acbb4f5b4cc4241843de6652fd2c5d19606.tar.gz -o inferd-v0.4.5-source.tar.gz
zsh build-prefill.sh inferd-v0.4.5-source.tar.gz
zsh install-vision-cache.sh
zsh install.sh
open "$HOME/Applications/Inferd Control.app"
```

Use `zsh install.sh` alone for the app and basic monitoring. The two patch scripts stage a separate engine directory. They keep the upstream installation and installed models available for rollback. Run `zsh install-vision-cache.sh --restore` to choose the standard vision frontend for the next start.

Under **模型与设置 → 上下文与调度 → KV 缓存精度**, choose 8-bit (default) or BF16. Each instance applies its own setting on restart. Gemma 4 uses BF16.

Open **模型与设置**, choose a compatible model, preview, and start it. The public defaults target the 27B preset with a 32K context, four requests and a 4 GiB KV pool. For other workloads use the [upstream sizing guide](https://github.com/Incept5-AI/inferd/blob/v0.4.5/docs/MACHINES.md). The app expects a trusted loopback server at `http://127.0.0.1:8300/v1`. Zcode sync is optional and only runs when you click **同步 Zcode**. It expects a pre-existing provider with the ID `inferd-local` and a model configuration to use as the template.

## Run multiple models

Use **实例** at the top of the panel to select a server. Port 8300 reads the existing settings and uses the existing Zcode provider. Click **+**, select an unused local port such as 8301, and choose a checkpoint for that instance. New instances start with a 32K context, 2 concurrent requests, a 4 GiB KV pool, and 8 snapshots. Saving settings leaves the process running with its applied settings until the next restart.

Start, stop and restart operate on the selected port. Force unload cancels active and queued requests on that port. The menu bar, monitor, log controls and **复制 API 地址** all follow the selected instance. The endpoints are independent, for example `http://127.0.0.1:8300/v1` and `http://127.0.0.1:8301/v1`.

To register an additional endpoint with Zcode, select it while running and click **同步 Zcode**. The app creates an independent provider such as `inferd-local-8301` using the `inferd-local` rule as a template. Stopped instances keep their provider rules so saved conversations can reconnect after a restart.

Each process has its own KV, vision cache and settings. For supported SSD caches, each added instance uses an `inferd-<port>` directory under its selected folder. All processes share the same physical memory and GPU. The app checks estimated free memory against the loaded weight and cache sizes when another managed instance is running.

## What the patches do

**Vision cache.** Stores already-computed BF16 image embeddings in RAM. When a client resends old screenshots, only cache misses run through the vision tower. The app exposes a byte limit, LRU or FIFO, and live image activity. With the Qwen3VL processor, byte-identical image files with warm entries also skip image decoding and resizing. File bytes, image count and pixel limits still apply. Restarting clears the visual cache.

**Prefill telemetry.** The native scheduler reports successful prompt rows and step time. The front end consumes these progress records for local monitoring, while OpenAI-compatible clients receive standard response events.

## Validate locally

```zsh
python3 -m pip install numpy
python3 -m unittest -v test_instances test_vision_feature_cache
swiftc -typecheck -parse-as-library InferdMenu.swift
PYTHONPATH="$HOME/.local/opt/inferd-0.4.5-panel/frontend" \
  "$HOME/.venvs/inferd/bin/python" tools/test_vision_source_cache.py
```

To benchmark the patched app on an idle server with the Flash-Next oQ4e preset, run `tools/benchmark_vision.py` under inferd's Python environment. It sends generated screenshots and writes local measurements. Select one or more stages (`single`, `parallel`, `mixed`, `long`) after the output JSON filename.

See the [19- and 47-image benchmark](docs/vision-cache-benchmark.md) for the pre-decode comparison and reproduction steps.

## License

[Apache-2.0](LICENSE). Upstream acknowledgments and patch provenance are in [NOTICE](NOTICE).
