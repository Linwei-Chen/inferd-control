#!/bin/zsh
# 准备下一次启动用的视觉缓存前端，保留官方安装目录和正在运行的进程。
set -euo pipefail
src=${0:A:h}
base="$HOME/.local/opt/inferd-0.4.5/frontend"
panel="$HOME/.local/opt/inferd-0.4.5-panel"
entry="$panel/frontend"
[[ -L "$entry" && -f "$base/vision.py" ]] || { print -u2 -- "找不到 inferd 0.4.5 控制台安装"; exit 1; }
current=$(readlink "$entry")
case "$current" in
    "$base"|"$panel"/frontend-vision-cache.*) ;;
    *) print -u2 -- "前端链接指向其他安装：$current"; exit 1 ;;
esac

stage=""
trap 'if [[ -n "$stage" && $(readlink "$entry") != "$stage" ]]; then
    /bin/rm -r -- "$stage"
fi' EXIT
case "${1:-}" in
    --restore)
        target="$base"
        ;;
    "")
        expected=52bc92f223dae92f29cee3f68dc282cf94bf348912e9778d32664de14ac42c8e
        print -r -- "$expected  $base/vision.py" | /usr/bin/shasum -a 256 -c
        stage=$(mktemp -d "$panel/frontend-vision-cache.XXXXXX")
        cp "$base"/*.py "$stage/"
        cp "$src/vision_feature_cache.py" "$stage/"
        (cd "$stage" && /usr/bin/patch -F 0 -p1 < "$src/vision-cache.patch")
        /usr/bin/python3 -m py_compile "$stage/vision.py" "$stage/vision_feature_cache.py"
        target="$stage"
        ;;
    *) print -u2 -- "用法：zsh install-vision-cache.sh [--restore]"; exit 2 ;;
esac

# 在同一目录原子替换 symlink。启动中的进程已经解析到原目录。
/usr/bin/python3 -B - "$entry" "$current" "$target" <<'PY'
import os
import sys
import tempfile
from pathlib import Path

entry, expected, target = sys.argv[1:]
with tempfile.TemporaryDirectory(dir=Path(entry).parent) as temp:
    replacement = Path(temp) / "frontend"
    replacement.symlink_to(target, target_is_directory=True)
    if os.readlink(entry) != expected:
        raise SystemExit("前端链接已被其他进程更改，请重新核对")
    os.replace(replacement, entry)
PY
print -r -- "$(readlink "$entry")"
