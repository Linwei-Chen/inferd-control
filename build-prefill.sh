#!/bin/zsh
# 仅编译调度器的遥测改动，沿用同一发行版的 Metal 组件。
set -euo pipefail
src=${0:A:h}
base="$HOME/.local/opt/inferd-0.4.5"
dest="$HOME/.local/opt/inferd-0.4.5-panel"
commit=1d4f0acbb4f5b4cc4241843de6652fd2c5d19606
grep -qx "commit $commit" "$base/build/BUILD-INFO"
stage=$(mktemp -d "$HOME/.local/opt/.inferd-panel.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT
tar -xzf "$1" -C "$stage" --strip-components=2 "inferd-$commit/engine/src" "inferd-$commit/engine/tools/server.mm"
cd "$stage"
/usr/bin/patch -p1 < "$src/native-prefill.patch"
/usr/bin/patch -p1 < "$src/native-kv-stats.patch"
mkdir -p build
/usr/bin/xcrun clang++ -std=c++20 -O2 -fobjc-arc -framework Metal -framework Foundation \
    -framework IOKit -framework IOSurface tools/server.mm -o build/inferd
ln -s "$base/build/core.metallib" build/core.metallib
ln -s "$base/build/BUILD-INFO" build/BUILD-INFO
ln -s "$base/frontend" frontend
cp "$base/run.sh" run.sh
cp "$base/tools/models.zsh" tools/models.zsh
if [[ -d "$dest" && -L "$dest/build/core.metallib" && "$(readlink "$dest/build/core.metallib")" == "$base/build/core.metallib" ]]; then
    /bin/mv -f "$stage/build/inferd" "$dest/build/inferd"
else
    [[ ! -e "$dest" ]] || { print -u2 -- "已存在：$dest"; exit 1; }
    /bin/mv "$stage" "$dest"
fi
print -r -- "$dest"
