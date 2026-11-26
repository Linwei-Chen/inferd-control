# Inferd Control 中文说明

Inferd Control 是 [inferd](https://github.com/Incept5-AI/inferd) 的开源 macOS 菜单栏控制台。它能看并发请求、首字、读入和出字速度，也能管理模型、上下文、投机解码、KV 缓存和图片缓存。

## 安装

1. 按 [inferd v0.4.5 发行说明](https://github.com/Incept5-AI/inferd/releases/tag/v0.4.5) 获取与本机 macOS 匹配的版本，核对校验和并解压到 `~/.local/opt/inferd-0.4.5`。
2. 在 inferd 目录里执行 `zsh install.sh --model 27b`。已有兼容模型时可执行 `zsh install.sh` 安装依赖，再从控制台选模型目录。
3. 按 [安装命令](README.md#install) 构建控制台、原生 Prefill 遥测和视觉缓存补丁，打开 `~/Applications/Inferd Control.app`。

控制台默认连接 `http://127.0.0.1:8300/v1`。可以在其他 OpenAI 兼容客户端填入这个地址。支持 Zcode 的可选同步功能，需先创建 ID 为 `inferd-local` 的本地供应商。

## 使用

- **监控**显示读入、出字、当前图片处理和最近三批图片的缓存命中。菜单栏可选固定宽度的多种显示样式。
- **模型与设置**中，「上下文与调度」下面是「图片与视觉缓存」。视觉缓存默认 256 MiB，填 `0` 关闭，可选 LRU 或 FIFO。
- **缓存与日志**把两种独立内存占用条放在一起。图片缓存保存算好的图片特征，文本前缀缓存保存模型读过上下文的状态。Qwen3VL 处理器收到文件内容完全相同的旧图时，命中后可跳过解码、缩放和视觉编码。
- **应用并重启**有空闲重启和强制重启。强制重启会中断运行和排队请求，两种重启都会清空内存里的缓存。

## 实机对照

Mac Studio M5 Ultra（30 核 CPU、64 核 GPU、256 GB），inferd v0.4.5，Qwen3.8-Flash-Next-oQ4e-mtp，单路，每组各测三次。旧版也已缓存视觉特征。新版多跳过一次解码和缩放。

| 全命中图片 | 旧版准备耗时 | 新版准备耗时 | 减少 |
| ---: | ---: | ---: | ---: |
| 19 张 | 1.5002 s | 0.0619 s | 95.9% |
| 47 张 | 3.7495 s | 0.1093 s | 97.1% |

这些是图片准备时间的中位数。整轮还要等文本模型读入和出字。混入一张新图时只编码那张新图。[完整实测数据与复现方法](docs/vision-cache-benchmark.md)

[Apache-2.0 许可证](LICENSE) · [上游项目说明](NOTICE)
