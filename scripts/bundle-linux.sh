#!/usr/bin/env bash
set -euo pipefail

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
agent="$(dirname "$repo")/nebula-agent"
export PATH="$HOME/.bun/bin:$HOME/.cargo/bin:$PATH"
export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-2}"
cd "$repo"
if [[ "${NEBULA_SKIP_RUNTIME_BUILD:-0}" != 1 ]]; then
  make -C "$agent" -j2 nebula
fi
bun install --frozen-lockfile
runtime_metadata="$(mktemp)"
trap 'rm -f "$runtime_metadata"' EXIT
"$agent/nebula" --version > "$runtime_metadata"
bun scripts/verify-release.ts "$runtime_metadata"
bun run desktop:build:linux

version="$(python3 -c 'import json; print(json.load(open("src-tauri/tauri.conf.json"))["version"])')"
output="${NEBULA_BUNDLE_OUTPUT:-$HOME/Downloads/Nebula}/$version-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$output/Nebula-portable/runtime"
cp src-tauri/target/release/bundle/deb/*.deb "$output/"
cp src-tauri/target/release/bundle/appimage/*.AppImage "$output/"
cp src-tauri/target/release/nebula-desktop "$output/Nebula-portable/Nebula"
cp "$agent/nebula" "$output/Nebula-portable/runtime/nebula"
chmod +x "$output/Nebula-portable/Nebula" "$output/Nebula-portable/runtime/nebula"
"$agent/nebula" --version > "$output/Nebula-portable/runtime-version.json"
printf '%s\n' 'Run ./Nebula. Requires GTK 3, WebKitGTK 4.1, libcurl and OpenSSL 3.' \
    'Built on Ubuntu 24.04; older glibc systems are not supported by this build.' \
    'All releases share ~/NebulaWorkspace. Provider credentials and chats persist in its .nebula directory.' \
    > "$output/Nebula-portable/README.txt"
tar -C "$output" -czf "$output/Nebula-portable-linux-x86_64.tar.gz" Nebula-portable
(cd "$output" && sha256sum ./*.deb ./*.AppImage ./*.tar.gz > SHA256SUMS)
printf '\nDesktop bundles: %s\n' "$output"
