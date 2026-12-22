#!/usr/bin/env bash
# One-command setup. Installs everything inside this folder; safe to run again.
#   scripts/setup.sh            toolchain and Python environment
#   scripts/setup.sh --python   Python environment only
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD

PY=${PYTHON311:-}
for c in python3.11 python3; do
  [ -n "$PY" ] && break
  if command -v "$c" >/dev/null && [ "$("$c" -c 'import sys; print("%d.%d" % sys.version_info[:2])')" = 3.11 ]; then PY=$c; fi
done
if [ ! -x .venv/bin/python ]; then # -I below: never import from the files in this folder
  if [ -n "$PY" ]; then "$PY" -I -m venv .venv
  elif command -v uv >/dev/null; then uv venv -q --seed --python 3.11 .venv
  else echo "Python 3.11 is required" >&2; exit 1; fi
fi
if .venv/bin/python -I -m pip --version >/dev/null 2>&1; then
  .venv/bin/python -I -m pip install -q --disable-pip-version-check -r factory/requirements.txt
else
  uv pip install -q --python .venv/bin/python -r factory/requirements.txt
fi
[ "${1:-}" = --python ] && exit 0

pin() { .venv/bin/python -I -c "import yaml; t = yaml.safe_load(open('factory/policy.yaml'))['toolchain']; print($1)"; }
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64) plat=darwin-arm64 ;;
  Linux-x86_64) plat=linux-x64 ;;
  *) echo "No pinned toolchain for $(uname -s) $(uname -m)" >&2; exit 1 ;;
esac
date=$(pin "t['oss_cad_suite']")
want=$(pin "t['sha256']['$plat']")
stamp=.tools/oss-cad-suite/.modus-$want
if [ ! -e "$stamp" ]; then
  file=oss-cad-suite-$plat-${date//-/}.tgz
  mkdir -p .tools/dl
  echo "Downloading $file (about 500 MB)"
  curl -fL --retry 3 -C - $([ -t 2 ] && echo --progress-bar || echo -sS) -o ".tools/dl/$file" \
    "https://github.com/YosysHQ/oss-cad-suite-build/releases/download/$date/$file"
  got=$( (sha256sum ".tools/dl/$file" 2>/dev/null || shasum -a 256 ".tools/dl/$file") | cut -d' ' -f1)
  if [ "$got" != "$want" ]; then echo "Checksum mismatch: got $got, want $want" >&2; rm -f ".tools/dl/$file"; exit 1; fi
  rm -rf .tools/oss-cad-suite
  tar -xzf ".tools/dl/$file" -C .tools
  rm -f ".tools/dl/$file"
  touch "$stamp"
fi

# The suite's vvp wrapper overrides PYTHONHOME, which breaks cocotb. The shim is that wrapper without
# the Python lines, because on Linux it also starts the suite's own loader. cocotb looks for vvp next
# to iverilog, so both need a shim.
suite=$root/.tools/oss-cad-suite
mkdir -p .tools/shims
sed -e '/PYTHON/d' -e "s|^release_bindir=.*|release_bindir=\"$suite/bin\"|" "$suite/bin/vvp" > .tools/shims/vvp
grep -q '^release_bindir="/' .tools/shims/vvp || { echo "Unexpected vvp wrapper in the suite" >&2; exit 1; }
cat > .tools/shims/iverilog <<EOF
#!/bin/sh
exec "$root/.tools/oss-cad-suite/bin/iverilog" "\$@"
EOF
chmod +x .tools/shims/vvp .tools/shims/iverilog

# The assembler is written in Rust. The compiler comes from your system; only its location is pinned
# here, because gates run with a minimal PATH. `./modus doctor` checks its version against policy.
for t in cargo rustc; do
  real=$(command -v "$t") || { echo "Rust is missing. Install it from https://rustup.rs" >&2; exit 1; }
  case $real in "$root"/*) echo "$t resolves to a shim; check PATH" >&2; exit 1 ;; esac
  if command -v rustup >/dev/null; then real=$(rustup which "$t"); fi
  printf '#!/bin/sh\nexec "%s" "$@"\n' "$real" > ".tools/shims/$t"
  chmod +x ".tools/shims/$t"
done
echo "Ready. Next: ./modus doctor"
