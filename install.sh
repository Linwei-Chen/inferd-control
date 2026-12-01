#!/bin/zsh
# 在安装了 inferd 的 Apple Silicon Mac 上运行。
set -euo pipefail
src=${0:A:h}
mkdir -p "$HOME/Applications"
stage=$(mktemp -d "$HOME/Applications/.inferd-build.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT
app="$stage/Inferd Control.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources" "$stage/modules"
cp "$src/AppIcon.icns" "$app/Contents/Resources/AppIcon.icns"
/usr/bin/swiftc -O -parse-as-library -module-cache-path "$stage/modules" \
  "$src/InferdMenu.swift" "$src/TokenUsage.swift" -o "$app/Contents/MacOS/InferdControl"
cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
    <key>CFBundleExecutable</key><string>InferdControl</string>
    <key>CFBundleIdentifier</key><string>local.inferd.control</string>
    <key>CFBundleName</key><string>Inferd Control</string>
    <key>CFBundleDisplayName</key><string>inferd 控制台</string>
    <key>CFBundleIconFile</key><string>AppIcon.icns</string>
    <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>1.1.17</string>
    <key>CFBundleVersion</key><string>20</string>
    <key>LSMinimumSystemVersion</key><string>15.0</string>
    <key>LSUIElement</key><true/>
</dict></plist>
PLIST
/usr/bin/plutil -lint "$app/Contents/Info.plist"
/usr/bin/codesign --force --sign - "$app"
/usr/bin/codesign --verify --strict "$app"
helpers="$HOME/Library/Application Support/InferdMenu/bin"
mkdir -p -m 700 "$helpers"
for script in observe.py vision_observer.py manage.py python-launcher.sh; do
  staged=$(mktemp "$helpers/.inferd-script.XXXXXX")
  cp "$src/$script" "$staged"
  chmod 755 "$staged"
  mv -f "$staged" "$helpers/$script"
done
destination="$HOME/Applications/Inferd Control.app"
if [[ -e "$destination" ]]; then
  backup="$HOME/Applications/.Inferd-Control-backup-$(date +%Y%m%d-%H%M%S)"
  mv "$destination" "$backup"
  mv "$app" "$destination" || { mv "$backup" "$destination"; exit 1; }
else
  mv "$app" "$destination"
fi
print -r -- "$destination"
