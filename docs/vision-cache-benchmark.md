# Vision cache before image decoding

## Mac Studio HTTP comparison (2026-11-27)

Mac Studio M5 Ultra, 30 CPU cores, 64 GPU cores, 256 GB unified memory. Both sides used the same inferd v0.4.5 native engine, Qwen3.8-Flash-Next-oQ4e-mtp, Qwen3VL processor, and 1 GiB LRU vision cache. One request ran at a time with temperature 0 and a maximum of eight output tokens. The inputs were generated PNGs with code-like text and dimensions of 640×480, 1280×720 or 1920×1080.

The baseline already cached the vision embeddings. It still decoded and resized all old screenshots. The new path verifies the file bytes and reuses the embeddings and image grids of identical warm images.

| Warm images | Input tokens | Old prep samples (s) | New prep samples (s) | Median old → new | Median reduction |
| ---: | ---: | --- | --- | --- | ---: |
| 19 | 17,938 | 1.5002, 1.4687, 1.6250 | 0.0725, 0.0619, 0.0440 | 1.5002 → 0.0619 s | 95.9% |
| 47 | 41,474 | 3.6340, 3.7495, 3.8626 | 0.1604, 0.1058, 0.1093 | 3.7495 → 0.1093 s | 97.1% |

Image preparation is timed inside the frontend. Both sides encoded zero screenshots in these six warm cases per side. Every new-path warm hit also skipped decoding and resizing. When comparing only runs with the same warm **text** prefix, HTTP completion took a median of **5.06 → 0.92 s** for 19 images (two samples per side, 17,920 cached input tokens), and **8.61 → 5.00 s** for 47 (three samples, 41,440 cached). HTTP time includes inference and can vary independently of image preparation.

The first 47-image cold seed after restarting the new frontend populated all 47 image entries. The HTTP client timed out at 150 s waiting for its reply. Warm tests resumed against those entries and subsequent requests completed. The cold seed is excluded from timings. These are single-request results for the stated workload.

## Functional checks

- Fresh 47-image seed produced 47 cache entries. Repeats reported 19/19 and 47/47 pre-decode hits and zero vision encodes.
- For 19 old images plus one new image, the old images used the early path and only the new image was encoded. Image preparation took 0.4075 s.
- Repacking a PNG produced a different file fingerprint. The request decoded the file, then reused the cached embedding of the same pixels.
- A malformed image returned HTTP 400. A subsequent request hit the cache and completed.
- Automated tests cover 19 and 47 hits with decoding and encoding disabled by test guards, zero resizing on hits, prompt and embedding order, and request limits on cache hits. Further cache tests cover eviction, disablement, and the lifetime of the file fingerprint.

A CPU-only frontend check used the real Qwen processor and synthetic preloaded feature tensors to exercise longer prompts. With identical prompt token IDs, image feature bytes and M-RoPE positions, the median image preparation was **1.953 → 0.187 s** for 19 images and 122,999 input tokens, and **4.575 → 0.288 s** for 47 images and 155,815 input tokens. These measurements exclude native inference.

## Reproduce

Use an idle local Inferd Control server on port 8300, the same model and inference settings for both sides, at least 64 allowed images per request, and a 1 GiB image cache. Run the `before` command with the image cache from [the prior Control revision](https://github.com/Linwei-Chen/inferd-control/tree/a0499356f6cd1e3110ea247d010d4d6ce8689047). Install the current patch and restart when idle before running `after`. The script generates its own images and prints timings and cache counters. The benchmark itself does not restart the server.

```zsh
"$HOME/.venvs/inferd/bin/python" tools/verify_live_early_images.py before
"$HOME/.venvs/inferd/bin/python" tools/verify_live_early_images.py after
```

Add `--skip-seed` to resume after the same image set is already fully cached.
