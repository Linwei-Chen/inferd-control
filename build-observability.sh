#!/bin/zsh
# 为已安装的正式版本构建同版本的控制台遥测与 QSA 引擎。
set -euo pipefail
src=${0:A:h}
archive=${1:A}
version=${2:-0.5.1}
case "$version" in
    0.5.1)
        commit=805da8ea906a5bb72084dbd01a9cbb445e0edf70
        suffix=panel-qsa
        qsa_patch=native-qsa-budget-051.patch
        ;;
    0.5.3)
        commit=aad79c9bedfa299deb19396948dadccdba6c5739
        suffix=panel
        qsa_patch=native-qsa-budget-053.patch
        ;;
    0.5.5)
        commit=f03b2d1efdd10c1b13c92755d0f310937365f8e8
        suffix=panel
        qsa_patch=native-qsa-budget-053.patch
        ;;
    0.5.6)
        commit=46ecfc12c73e6860e8908c68ca5a0a3e85a24242
        suffix=panel
        qsa_patch=native-qsa-budget-053.patch
        ;;
    *)
        print -u2 -- "不支持的 inferd 版本：$version"
        exit 2
        ;;
esac
opt_dir=${INFERD_CONTROL_OPT_DIR:-"$HOME/.local/opt"}
base="$opt_dir/inferd-$version"
dest="$base-$suffix"
grep -qx "commit $commit" "$base/build/BUILD-INFO"
stage=$(mktemp -d "$opt_dir/.inferd-panel-$version.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT
tar -xzf "$archive" -C "$stage" --strip-components=2 \
    "inferd-$commit/engine/src" "inferd-$commit/engine/tools/server.mm" "inferd-$commit/engine/tools/sched_engine.h"
cd "$stage"
/usr/bin/patch -p1 < "$src/native-observability-051.patch"
/usr/bin/patch -p1 < "$src/$qsa_patch"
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
