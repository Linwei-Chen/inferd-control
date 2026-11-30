#!/bin/zsh
# 为正式 0.5.1 构建独立的控制台遥测与 QSA 设置引擎。
set -euo pipefail
src=${0:A:h}
base="$HOME/.local/opt/inferd-0.5.1"
dest="$HOME/.local/opt/inferd-0.5.1-panel-qsa"
commit=805da8ea906a5bb72084dbd01a9cbb445e0edf70
archive=${1:A}
grep -qx "commit $commit" "$base/build/BUILD-INFO"
stage=$(mktemp -d "$HOME/.local/opt/.inferd-panel-051.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT
tar -xzf "$archive" -C "$stage" --strip-components=2 \
    "inferd-$commit/engine/src" "inferd-$commit/engine/tools/server.mm" "inferd-$commit/engine/tools/sched_engine.h"
cd "$stage"
/usr/bin/patch -p1 < "$src/native-observability-051.patch"
/usr/bin/patch -p1 < "$src/native-qsa-budget-051.patch"
mkdir -p build dist/build
/usr/bin/xcrun clang++ -std=c++20 -O2 -fobjc-arc -framework Metal -framework Foundation \
    -framework IOKit -framework IOSurface tools/server.mm -o dist/build/inferd
touch dist/build/QSA-BUDGET-8192
for file in "$base"/build/*; do
    [[ ${file:t} == inferd ]] || ln -s "$file" "dist/build/${file:t}"
done
for name in frontend tools; do
    ln -s "$base/$name" "dist/$name"
done
cp "$base/run.sh" dist/run.sh
if [[ -d "$dest" && -L "$dest/build/core.metallib" && "$(readlink "$dest/build/core.metallib")" == "$base/build/core.metallib" ]]; then
    /bin/mv -f "$stage/dist/build/inferd" "$dest/build/inferd"
    /bin/mv -f "$stage/dist/build/QSA-BUDGET-8192" "$dest/build/QSA-BUDGET-8192"
else
    [[ ! -e "$dest" ]] || { print -u2 -- "已存在：$dest"; exit 1; }
    /bin/mv "$stage/dist" "$dest"
fi
print -r -- "$dest"
