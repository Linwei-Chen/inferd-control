# Inferd Control

[简体中文](README.zh-CN.md)

Inferd Control is an independent SwiftUI menu-bar app for [inferd](https://github.com/Incept5-AI/inferd), the Apple Silicon inference engine. The current interface is in Simplified Chinese.

- Watch aggregate Prefill and Decode in the menu bar. The popover shows per-request progress, timings, and recent results.
- See which images are being encoded, how many embeddings were reused, and how much memory the vision and KV caches use.
- Choose local checkpoints, set context and concurrency, configure decoding and caches, and restart safely when idle.
- Optionally sync the local model list to an existing Zcode provider. Other clients can use the localhost OpenAI-compatible endpoint directly.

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

Open **模型与设置**, choose a compatible model, preview, and start it. The public defaults target the 27B preset with a 32K context, four requests and a 4 GiB KV pool. For other workloads use the [upstream sizing guide](https://github.com/Incept5-AI/inferd/blob/v0.4.5/docs/MACHINES.md). The app expects a trusted loopback server at `http://127.0.0.1:8300/v1`. Zcode sync is optional and only runs when you click **同步 Zcode**. It expects a pre-existing provider with the ID `inferd-local` and a model configuration to use as the template.

## What the patches do

**Vision cache.** Stores already-computed BF16 image embeddings in RAM. When a client resends old screenshots, only cache misses run through the vision tower. The app exposes a byte limit, LRU or FIFO, and live image activity. With the Qwen3VL processor, byte-identical image files with warm entries also skip image decoding and resizing. File bytes, image count and pixel limits still apply. Restarting clears the visual cache.

**Prefill telemetry.** The native scheduler reports successful prompt rows and step time. The front end consumes these progress records for local monitoring, while OpenAI-compatible clients receive standard response events.

## Validate locally

```zsh
python3 -m pip install numpy
python3 -m unittest -v test_vision_feature_cache
swiftc -typecheck -parse-as-library InferdMenu.swift
PYTHONPATH="$HOME/.local/opt/inferd-0.4.5-panel/frontend" \
  "$HOME/.venvs/inferd/bin/python" tools/test_vision_source_cache.py
```

To benchmark the patched app on an idle server with the Flash-Next oQ4e preset, run `tools/benchmark_vision.py` under inferd's Python environment. It sends generated screenshots and writes local measurements. Select one or more stages (`single`, `parallel`, `mixed`, `long`) after the output JSON filename.

See the [19- and 47-image benchmark](docs/vision-cache-benchmark.md) for the pre-decode comparison and reproduction steps.

## License

[Apache-2.0](LICENSE). Upstream acknowledgments and patch provenance are in [NOTICE](NOTICE).
