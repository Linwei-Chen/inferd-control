# Inferd Control

[简体中文](README.zh-CN.md)

Inferd Control is an independent SwiftUI menu-bar app for [inferd](https://github.com/Incept5-AI/inferd), the Apple Silicon inference engine. The current interface is in Simplified Chinese.

- Watch aggregate Prefill and Decode in the menu bar. The popover shows per-request progress, timings, and recent results.
- See which images are being encoded, how many embeddings were reused, and how much memory the vision and KV caches use.
- Run multiple checkpoints on separate localhost ports, with independent context, concurrency, decoding and cache settings.
- Optionally sync the local model list to an existing Zcode provider. Other clients can use the localhost OpenAI-compatible endpoint directly.

Open **用量** to see completed requests and input, cached input, uncached input, and output tokens. Choose today's usage, the last 7 or 30 calendar days, or all available history for the selected instance or all configured instances. It reads the control panel's existing logs under `~/inference/logs`, including history from stopped instances.

## Version 1.1.21

- An idle restart retries until the selected instance has no active requests. Cancel the wait from the panel before loading begins.
- Failed drain requests release their lease. The updated frontend also expires a lease automatically if the app or helper exits.
- GLM checks system memory before loading and engine allocation after warm-up. Zcode sync offers the GLM checkpoint's Low, High and Max reasoning levels.
- Stale KV samples fall back to a direct cache refresh. Usage logging runs off the inference event loop. Settings, applied settings and the shared KV total are committed atomically.

Install the new app to update the UI and management helper. The lease timeout and asynchronous logging take effect per instance the next time it starts. The first settings write migrates the original files into `profiles.json` in Application Support. The previous files remain as a pre-migration backup.

## Version 1.1.20

Select **GLM-5.3-Flash…** and choose a supported MLX checkpoint directory. The app previews the memory estimate and starts inferd 0.5.6’s independent GLM engine, defaulting to four requests and 20,480 tokens per request. It can report HTTP and Decode activity. The GLM engine provides RAM prefix caching with its own slots. MTP, DFlash, shared KV, SSD prefix caching and native Prefill telemetry are unavailable on this path.

**模型与设置 → 整机 GPU 内存** displays Metal’s recommended working set and the macOS override. On 256 GB Macs it offers an administrator-authorized 240 GiB override and a return to automatic. Keep automatic when Metal already reports enough memory. This control affects all GPU applications on the Mac.

## Version 1.1.19

The shared KV minimum can be set to 0 GiB. Inferd 0.5.6 keeps one allocation extent in this mode.

## Version 1.1.18

Adds inferd 0.5.6 support, opt-in shared KV budgeting for compatible Qwen instances, and live shared and per-instance KV usage. The **用量** tab adds local token usage history.

## Version 1.1.16

The matching inferd 0.5.5 build supports live Prefill, Decode, and KV and image-cache monitoring. Inferd 0.5.5 fixes a request-delivery stall that could delay concurrent turns with long screenshot histories. [Upstream release notes](https://github.com/Incept5-AI/inferd/releases/tag/v0.5.5)

## Version 1.1.15

The matching inferd 0.5.3 build provides live Prefill and periodic KV cache statistics for Qwen. Flash-Next can use its checkpoint's QSA budget or select 2,048, 4,096, or 8,192. Existing 0.5.1 and 0.4.5 installations remain supported.

## Version 1.1.14

Open **模型与设置 → 推理预设与精度** to see what `exact`, `fast` and `legacy` select. The card shows the preset defaults for attention queries, INT8 activations, expert Prefill and Flash-Next's attention and router precision. KV precision, QA8 and PF8 are editable here. The running preset is shown separately from the current selection. Kernel use can depend on the checkpoint, hardware and batch size. Scheduling stays under **上下文与调度**.

## Version 1.1.13

On inferd 0.5.1, **模型与设置 → 上下文与调度** exposes the numerical preset, Prefill-only step, and mixed-load Prefill expansion threshold. The Flash-Next defaults are `exact`, 8-bit KV, a 2,048-token base step, an 8,192-token Prefill-only step and `PREFILL_PRIO=0`. With this threshold, a new prompt shares the base step with requests already decoding. The standard checkpoint supplies its 2,048-token QSA budget and the engine defaults to three MTP drafts. Explicit stored step, KV precision, and QSA overrides are still respected on the next launch.

## Version 1.1.12

The panel header shows the control app version and the inferd version reported by the selected instance. Click the menu-bar item to open the panel, then click the same item again to close it. Clicking outside also closes it.

## Version 1.1.10

Model loading runs in the background. The panel shows the affected port and elapsed time, and you can keep monitoring or switch to another instance while the operation runs.

## Version 1.1.9

On the optional native build, **模型与设置 → 上下文与调度 → QSA 注意力预算** lets a Flash-Next instance use the checkpoint default (2,048 for the official model), 4,096, or 8,192 selected tokens per query. The experimental presets keep the model's four-token index groups. A larger budget reads more of the retrieved history and can increase latency and temporary GPU memory. The driver allocates the buffers at startup, so a change takes effect when the selected instance restarts. **缓存与日志** shows the value reported by the running engine.

Version 1.1.9 introduced the native inferd 0.5.1 integration. The 0.4.5 installation remains supported as a fallback.
On 0.5.1, the app uses inferd's built-in visual cache, displays its activity, and supports the configured byte budget and
LRU/FIFO choice. The optional native telemetry build adds live Prefill and periodic KV statistics for the shared Qwen engine.

The default two-line readout uses a narrower, fixed-width menu item. Hold Command and drag the status item to reorder it in the macOS menu bar. The app displays the live Prefill and Decode rates when available and can show recent averages between requests. Prefill, SSD cache and sampling controls are visible directly in **模型与设置**.

## Install

Inferd Control supports **inferd 0.5.6** on Apple Silicon. The pairing was verified on macOS 27 with Xcode 27.2.

1. On macOS 27, download the Apple Silicon archive and its checksum. Verify it with `shasum -a 256 -c inferd-0.5.6-macos27-arm64.tar.gz.sha256`, then extract it into `~/.local/opt`. [inferd 0.5.6 release](https://github.com/Incept5-AI/inferd/releases/tag/v0.5.6)

   For other macOS versions, follow the upstream requirements and source packaging instructions for the `v0.5.6` tag. The installed engine should have `run.sh` and `build/BUILD-INFO` under `~/.local/opt/inferd-0.5.6`. [Upstream source build instructions](https://github.com/Incept5-AI/inferd/blob/v0.5.6/README.md#building-from-source)
2. From `~/.local/opt/inferd-0.5.6`, run `zsh install.sh --venv "$HOME/.venvs/inferd-0.5.6"`. Add `--model 27b` to get the default 27B checkpoint, or choose an existing compatible checkpoint in the app. Image input may also require `torchvision` matching PyTorch in this environment. Keeping this environment separate preserves the previous install for rollback.
3. Download and extract the Inferd Control 1.1.21 source archive. Run the commands below from the extracted directory. [Inferd Control 1.1.21 release](https://github.com/Linwei-Chen/inferd-control/releases/tag/v1.1.21)

```zsh
curl -fL https://github.com/Incept5-AI/inferd/archive/46ecfc12c73e6860e8908c68ca5a0a3e85a24242.tar.gz -o inferd-v0.5.6-source.tar.gz
zsh build-observability.sh inferd-v0.5.6-source.tar.gz 0.5.6
zsh install.sh
open "$HOME/Applications/Inferd Control.app"
```

The matching build installs into `~/.local/opt/inferd-0.5.6-panel`. The app selects it when the instance next starts. Existing supported installations of 0.5.5, 0.5.3, 0.5.1, and 0.4.5 remain available. Leave QSA on **按模型** to use the value stored with the weights. The upstream frontend's `/v1/requests` endpoint reports request stages.

### Shared KV with inferd 0.5.6

In **模型与设置 → 上下文与调度**, enable **加入共享 KV**. Set the shared total once. Other compatible Qwen instances use it when they join. Each instance defaults to a 2 GiB minimum. A minimum of 0 keeps one allocation extent, and a cap of 0 lets the instance request up to the shared total. Apply the setting to each participating instance. Instances keep separate ports and cache contents. **缓存与日志** shows memory assigned to the shared pool and to the selected instance. [Shared KV guide](https://github.com/Incept5-AI/inferd/blob/v0.5.6/docs/SERVING.md#elastic-kv-several-models-on-one-mac)

For existing Qwen profiles, the app applies the saved numerical preset and KV precision. Use the upstream CLI for the independent DeepSeek and Hy4 servers or to load GGUF models directly.

Under **模型与设置 → 上下文与调度 → KV 缓存精度**, choose 8-bit (default) or BF16. Each instance applies its own setting on restart. Gemma 4 uses BF16.

Open **模型与设置**, choose a compatible model, preview, and start it. The public defaults target the 27B preset with a 32K context, four requests and a 4 GiB KV pool. The app expects a trusted loopback server at `http://127.0.0.1:8300/v1`. Zcode sync is optional and only runs when you click **同步 Zcode**. It expects a pre-existing provider with the ID `inferd-local` and a model configuration to use as the template. [Upstream sizing guide](https://github.com/Incept5-AI/inferd/blob/v0.5.5/docs/MACHINES.md)

## Run multiple models

Use **实例** at the top of the panel to select a server. Port 8300 reads the existing settings and uses the existing Zcode provider. Click **+**, select an unused local port such as 8301, and choose a checkpoint for that instance. New instances start with a 32K context, 2 concurrent requests, a 4 GiB KV pool, and 8 snapshots. Saving settings leaves the process running with its applied settings until the next restart.

Start, stop and restart operate on the selected port. Force unload cancels active and queued requests on that port. The menu bar, monitor, log controls and **复制 API 地址** all follow the selected instance. The endpoints are independent, for example `http://127.0.0.1:8300/v1` and `http://127.0.0.1:8301/v1`.

To register an additional endpoint with Zcode, select it while running and click **同步 Zcode**. The app creates an independent provider such as `inferd-local-8301` using the `inferd-local` rule as a template. Stopped instances keep their provider rules so saved conversations can reconnect after a restart.

Each process has its own cache contents and settings. Participating Qwen instances can draw from a shared KV memory budget. For supported SSD caches, each added instance uses an `inferd-<port>` directory under its selected folder. All processes share the same physical memory and GPU. The app checks estimated free memory against the loaded weight and cache sizes when another managed instance is running.

## What the patches do

**Vision cache.** On 0.5.1, the upstream implementation stores BF16 image embeddings in RAM. The app reads its activity and exposes a byte limit and LRU/FIFO policy. With Qwen3VL, byte-identical image files with warm entries also skip decoding and resizing. File bytes, image count and pixel limits still apply. Restarting clears the visual cache.

**Prefill telemetry.** The native scheduler reports successful prompt rows and step time. The front end consumes these progress records for local monitoring, while OpenAI-compatible clients receive standard response events.

## Validate locally

```zsh
python3 -m pip install numpy
python3 -m unittest -v test_instances test_observe test_vision_feature_cache
swiftc -typecheck -parse-as-library InferdMenu.swift TokenUsage.swift
swiftc -D INFERD_CONTROL_TEST -parse-as-library InferdMenu.swift TokenUsage.swift tools/test_loading.swift -o /tmp/inferd-test-loading
/tmp/inferd-test-loading
python3 tools/verify_051.py 18351 --exercise-drain --image-limit 4
PYTHONPATH="$HOME/.local/opt/inferd-0.4.5-panel/frontend" \
  "$HOME/.venvs/inferd/bin/python" tools/test_vision_source_cache.py
```

To benchmark the patched app on an idle server with the Flash-Next oQ4e preset, run `tools/benchmark_vision.py` under inferd's Python environment. It sends generated screenshots and writes local measurements. Select one or more stages (`single`, `parallel`, `mixed`, `long`) after the output JSON filename.

For QSA, run `tools/verify_qsa_budget.py PORT CHECKPOINT/tokenizer.json RESULT.jsonl --budget 4096` under the inferd Python environment. Use an isolated port while the primary service is idle. With the same checkpoint and settings, repeat at 2,048 and compare the 32K cold responses, 128K retrieval examples, and 32K cached continuations. The test uses generated fixtures, with one pass per case unless you pass `--repeats` for the cold performance rows.

See the [19- and 47-image benchmark](docs/vision-cache-benchmark.md) for the pre-decode comparison and reproduction steps.

See the [Flash-Next concurrency benchmark](docs/benchmarks/flash-next-m5-ultra/) for 30 test cases on a 64-GPU-core M5 Ultra Mac Studio, including Preset, MTP, QSA and KV comparisons, timing and memory data, and Quick64 reproduction steps.

[Inferd 0.5.6 context-length and concurrency results](docs/benchmarks/flash-next-m5-ultra/inferd-0.5.6-2026-12-02/) include single-stream cold prefill up to 204,800 tokens, cold and warm batches of 1–16 requests at 32,768 tokens per request, and per-request timing CSVs.

## License

[Apache-2.0](LICENSE). Upstream acknowledgments and patch provenance are in [NOTICE](NOTICE).
