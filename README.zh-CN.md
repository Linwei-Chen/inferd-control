# Inferd Control 中文说明

Inferd Control 是 [inferd](https://github.com/Incept5-AI/inferd) 的开源 macOS 菜单栏控制台。它能看并发请求、首字、读入和出字速度，也能管理模型、上下文、投机解码、KV 缓存和图片缓存。

## 安装

Inferd Control 支持 Apple 芯片 Mac 上的 **inferd 0.5.6**。配套构建已在 macOS 27 和 Xcode 27.2 上验证。

1. macOS 27 用户下载 Apple Silicon 安装包和校验文件。用 `shasum -a 256 -c inferd-0.5.6-macos27-arm64.tar.gz.sha256` 校验，再解压到 `~/.local/opt`。[inferd 0.5.6 发行页](https://github.com/Incept5-AI/inferd/releases/tag/v0.5.6)

   使用其他 macOS 版本时，按上游 `v0.5.6` 标签的系统要求和源码打包步骤操作。安装完后，`~/.local/opt/inferd-0.5.6` 下应有 `run.sh` 和 `build/BUILD-INFO`。[上游源码构建说明](https://github.com/Incept5-AI/inferd/blob/v0.5.6/README.md#building-from-source)
2. 进入 `~/.local/opt/inferd-0.5.6`，执行 `zsh install.sh --venv "$HOME/.venvs/inferd-0.5.6"`。如果要下载默认 27B 模型，加 `--model 27b`。已有兼容模型可在控制台选择目录。使用图片输入时，可能需要在这个环境里安装与 PyTorch 匹配的 `torchvision`。单独安装 Python 环境，方便回退到旧版。
3. 下载并解压 Inferd Control 1.1.21 源码，在解压目录运行以下命令。[Inferd Control 1.1.21 发行页](https://github.com/Linwei-Chen/inferd-control/releases/tag/v1.1.21)

```zsh
curl -fL https://github.com/Incept5-AI/inferd/archive/46ecfc12c73e6860e8908c68ca5a0a3e85a24242.tar.gz -o inferd-v0.5.6-source.tar.gz
zsh build-observability.sh inferd-v0.5.6-source.tar.gz 0.5.6
zsh install.sh
open "$HOME/Applications/Inferd Control.app"
```

配套引擎安装到 `~/.local/opt/inferd-0.5.6-panel`，在控制台下次启动 Qwen 实例时使用。已有 0.5.5、0.5.3、0.5.1 和 0.4.5 安装仍可使用。DeepSeek、Hy4 专用服务和 GGUF 模型可通过上游命令行启动。

### inferd 0.5.6 共享 KV

打开「模型与设置 → 上下文与调度 → 加入共享 KV」。整机共享总额只设一次，其他兼容的 Qwen 实例打开开关后沿用。每个实例默认保留 2 GiB。最低保留填 0 时，引擎会保留一个分配块。上限填 0 可按需使用共享额度。参与实例各自应用设置后生效，端口和 KV 内容依旧各自管理。在「缓存与日志」可以同时查看整机共享池和当前实例的用量。[共享 KV 文档](https://github.com/Incept5-AI/inferd/blob/v0.5.6/docs/SERVING.md#elastic-kv-several-models-on-one-mac)

控制台默认连接 `http://127.0.0.1:8300/v1`。可以在其他 OpenAI 兼容客户端填入这个地址。支持 Zcode 的可选同步功能，需先创建 ID 为 `inferd-local` 的本地供应商。

## 使用

- **1.1.21** 修复排空超时后服务拒绝新请求的问题。「空闲时重启」会继续等待，可在实际加载前取消。KV 快照过期时会重新查询，统计日志改为后台写入。GLM 启动前核对系统余量，预热后核对实际分配。同步到 Zcode 时提供适用于 GLM 的低、高和极高三档。
- 安装新版即更新菜单栏和管理助手。排空自动过期与后台日志会在每个实例下次启动时生效。首次保存会把设置、已应用配置和共享 KV 总额一起写入 Application Support 下的 `profiles.json`，原设置文件作为迁移前备份保留。
- **1.1.20** 支持 inferd 0.5.6 的 GLM-5.3-Flash 独立引擎。在「模型与设置」点「GLM-5.3-Flash…」选兼容权重目录，再点「预览」查看启动内存估算。默认 4 路，每路 20,480 token。当前 GLM 路径使用独立内存前缀缓存，支持文本、工具调用和 Decode 监控。MTP、DFlash、共享 KV、SSD 前缀缓存和原生 Prefill 进度暂不可用。
- 「模型与设置 → 整机 GPU 内存」显示当前 Metal 推荐工作集与 macOS 上限。256 GB Mac 可手动设置 240 GiB，也可恢复自动。修改需要系统管理员授权，对整台 Mac 生效。加载 GLM 时会核对所需内存及已运行实例的占用。
- **1.1.19** 允许共享 KV 的「本实例最低保留」填 0，按引擎允许的最小分配单位运行。
- **1.1.18** 支持 inferd 0.5.6。新增共享 KV 设置与用量显示，并加入历史 Token 用量统计。
- **用量**可按当前实例或所有已配置实例查看今天、近 7 天、近 30 天和全部历史。统计已完成请求的次数、输入总量、缓存输入、未命中输入与输出，数据来自 `~/inference/logs` 的已有控制台日志。模型卸载后也能查看日志中的历史用量。
- **1.1.16** 支持 inferd 0.5.5，可查看实时 Prefill、Decode、KV 和图片缓存。上游 0.5.5 修复了大量旧截图随历史发送时可能堵住其他请求的问题。[上游发布说明](https://github.com/Incept5-AI/inferd/releases/tag/v0.5.5)
- **1.1.15** 配套的 inferd 0.5.3 可显示 Qwen 实时 Prefill 和定期更新的 KV 缓存用量。Flash-Next 的 QSA 预算可沿用模型默认值，或手动选择 2048、4096、8192。
- **1.1.14** 在「模型与设置 → 推理预设与精度」集中显示 `exact`、`fast`、`legacy` 的默认值。可以直接调整 KV 精度、QA8 和 PF8。ATTN_IQ、W4A8、专家预填充和 Flash-Next 专有精度选项显示该预设的行为，实际内核会根据模型、机器及批次选择。调度步长及 QSA 仍在「上下文与调度」。
- **1.1.13** 在「模型与设置 → 上下文与调度」提供推理预设、纯读入步长和混跑扩块门槛。Flash-Next 默认使用 `exact`、8-bit KV、基础步长 2048、纯读入步长 8192、`PREFILL_PRIO=0`。门槛为 0 时，新请求读入与旧请求出字共用基础步长。标准权重默认 QSA 2048，引擎默认 MTP 每轮 3 个草稿。已有实例保存的基础步长、KV 精度和 QSA 覆盖值在下次启动时继续生效。
- **1.1.12** 在面板顶部的模型名下方显示控制台版本和所选实例的 inferd 版本。菜单栏按钮点一次展开，再点一次收起，点面板外也能收起。
- **监控**显示读入、出字、当前图片处理和最近三批图片的缓存命中。菜单栏可选固定宽度的多种显示样式。
- **1.1.5** 缩窄了默认的两行数字显示。按住 Command 拖动菜单栏图标即可调整位置。读入和出字优先显示实时速度，空闲时可显示平均速度。
- **模型与设置**中，「上下文与调度」下面是「图片与视觉缓存」。视觉缓存默认 256 MiB，填 `0` 关闭，可选 LRU 或 FIFO。
- 「读入与 SSD 缓存」和「采样与思考」直接在模型设置中显示。
- **缓存与日志**把两种独立内存占用条放在一起。图片缓存保存算好的图片特征，文本前缀缓存保存模型读过上下文的状态。Qwen3VL 处理器收到文件内容完全相同的旧图时，命中后可跳过解码、缩放和视觉编码。
- **应用并重启**有空闲重启和强制重启。强制重启会中断运行和排队请求，两种重启都会清空内存里的缓存。
- 加载和卸载在后台运行。面板显示目标端口和经过时间，可以继续切页、查看监控和切换其他实例。
- Flash-Next 的「上下文与调度 → QSA 注意力预算」提供按模型（官方权重为 2048）、4096、8192 三档。需先编译原生引擎。每个索引组为 4 token。较大的预算能让模型从长历史里选读更多内容，也可能增加耗时和显存。设置按实例保存，重启后生效。在「缓存与日志 → 当前服务」可核对引擎报告的实际值。

## 多个模型同时运行

「模型与设置 → 推理预设与精度 → KV 缓存精度」默认为 8-bit，也可选 BF16。设置在所选实例重启后生效。Gemma 4 使用 BF16。

通过面板顶部的「实例」切换服务。默认 8300 读取旧设置。点「＋」添加其他端口，例如 8301，然后选模型。新实例默认 32K 上下文、2 路并发、4 GiB KV、8 个快照。「保存设置」只保存参数，「加载并启动」「应用并重启」「卸载」只操作选中的实例。「卸载」可选空闲卸载或强制卸载。强制卸载会中断该端口正在运行和排队的请求。

菜单栏、监控、缓存、日志和「复制 API 地址」随选中实例切换。运行后点「同步 Zcode」，可登记独立供应商 `inferd-local-8301`，地址为 `http://127.0.0.1:8301/v1`。原有 8300 供应商继续供此前的会话使用。

各实例保存自己的 KV 和视觉缓存内容。开启共享 KV 的兼容 Qwen 实例可以共用一份 KV 内存额度。启用 SSD 缓存的附加实例在所选文件夹中用 `inferd-<端口>` 子目录。所有实例都使用同一台 Mac 的内存和 GPU。

## 实机对照

**Flash-Next 并发。** [30 项速度与内存评测](docs/benchmarks/flash-next-m5-ultra/) 对比 1、4、8 路的预设、MTP、QSA 和 KV 精度。附逐轮与逐请求数值、32K 冷读入和混跑对照，以及 Quick64 复现步骤。

[Inferd 0.5.6 上下文与并发实测](docs/benchmarks/flash-next-m5-ultra/inferd-0.5.6-2026-12-02/) 补充单路冷读至 204,800 token，以及每路 32,768 token 的 1–16 路冷暖对照，附逐请求 CSV。

Mac Studio M5 Ultra（30 核 CPU、64 核 GPU、256 GB），inferd v0.4.5，Qwen3.8-Flash-Next-oQ4e-mtp，单路，每组各测三次。旧版也已缓存视觉特征。新版多跳过一次解码和缩放。

| 全命中图片 | 旧版准备耗时 | 新版准备耗时 | 减少 |
| ---: | ---: | ---: | ---: |
| 19 张 | 1.5002 s | 0.0619 s | 95.9% |
| 47 张 | 3.7495 s | 0.1093 s | 97.1% |

这些是图片准备时间的中位数。整轮还要等文本模型读入和出字。混入一张新图时只编码那张新图。[完整实测数据与复现方法](docs/vision-cache-benchmark.md)

[Apache-2.0 许可证](LICENSE) · [上游项目说明](NOTICE)
