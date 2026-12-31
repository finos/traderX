#!/usr/bin/env bash
# Run the pinned MoonBit compiler under Node, without installing a global CLI.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
cd "$work"

release='v1.0.0-rc3%2B59b6157b9'
digest='030375a9bc2639bbcb8ce38edb91d21a22460bf8a3318010c6cc14991ff4a8f1'
curl -fsSL "https://github.com/moonbitlang/moonbit-compiler/releases/download/$release/moonbit-wasm.tar.gz" -o sdk.tar.gz
echo "$digest  sdk.tar.gz" | sha256sum -c - >&2
tar -xzf sdk.tar.gz
tar -xzf core.tar.gz

moonc() { node --stack-size=4096 moonc.js "$@"; }
# Mirror the release JS source selection in this SDK's core/builtin/moon.pkg.
sources=()
for f in core/builtin/*.mbt; do
  case "$f" in
    *_js_wasm.mbt) ;;
    *test.mbt|*_debug.mbt|*_native.mbt|*_wasm.mbt|*_nonjs.mbt) continue ;;
    */double_min_max.mbt|*/double_round.mbt|*/stringbuilder_buffer.mbt) continue ;;
  esac
  sources+=("$f")
done
moonc build-package -target js -pkg moonbitlang/core/builtin -o builtin.core "${sources[@]}"
echo 'using @builtin {type Int}' > imports.mbt
moonc build-package -target js -pkg traderx/matcher -i builtin.mi -o fill.core imports.mbt "$here/fill.mbt"
moonc link-core -target js -js-format esm -main traderx/matcher -exported_functions fill \
  builtin.core fill.core -o fill.mjs
python3 -B "$here/../check.py" node "$here/run.mjs" "$PWD/fill.mjs"
