# Rattle on a smaller machine

Can we try the matcher without bootstrapping the self-hosted compiler?
The upstream [Stage 0 script](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/reference/stage0/README.md)
uses AnTT to compile a small program. Resolving `std` alone needs 17 GB
according to upstream. The matcher only uses primitive integers and control
flow, so we supplied a [minimal core crate](core/lib.rt) containing an
empty prelude. No upstream compiler files were changed. The program uses
the process exit status in place of the lab's standard input and output
adapter. This shortcut is specific to this small exercise.

There are two independent experiments here.

- [main.rt](app/main.rt) tests the signed 32-bit calculation for all 4,096
  pairs from 1 through 64 and eight explicit examples from the shared set.
  Exit codes 1–8 identify the boundary checks, 9 identifies the small grid,
  and 0 means all passed. This is a subset of the 8,327 cases.
- [Lib.antt](model/src/Lib.antt) models just the split over mathematical
  natural numbers. For every `n`, the fill plus `floor(n / 2)` equals `n`,
  and the fill is either equal to the remainder or one larger. This does
  not check the threshold branch, fixed-width operations or the executable.

Stage 0 requires `--unproved`. It skips borrow and contract checking.
The backend's proof and a separate arithmetic theorem give **no proof
of this Rattle program**. Review the [threat model](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/THREAT_MODEL.md)
and run only trusted inputs in an isolated, disposable environment.

## What ran

On x86-64 Linux with four CPUs and a 16 GiB memory limit, building the
AnTT tools took 12 min 9 s. The minimal Stage 0 build took another 5 min
4 s with a fresh cache. The 32 KiB executable exited 0 on all 4,104 checks.
Stage 0 reported no skipped items or uncompiled functions. These are
single observations on a shared machine, including bootstrap work. They
do not measure normal incremental builds or application throughput.

## Build the checker

Start in this directory on x86-64 Linux with AVX2, Bash, GNU tools, a C
compiler, Git and rustup. Use paths without whitespace for the upstream
manifest. The following commands keep the checkout and outputs outside
TraderX. Use a new directory for each build to avoid stale proofs and code.

```bash
set -euo pipefail
here="$PWD"
run="$(mktemp -d)"
rev=3237c1496bb7566637d2bacf51c67d8c984d4e56
git init -q "$run/source"
git -C "$run/source" fetch --depth 1 https://github.com/anthropics/rattle.git "$rev"
git -C "$run/source" checkout -q --detach "$rev"
export CARGO_TARGET_DIR="$run/target"
(
  cd "$run/source/antt"
  export RUSTUP_TOOLCHAIN=nightly-2026-08-15
  rustup toolchain install "$RUSTUP_TOOLCHAIN" --profile minimal
  CARGO_PROFILE_RELEASE_OPT_LEVEL=1 CARGO_PROFILE_RELEASE_LTO=false \
    CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16 CARGO_PROFILE_RELEASE_OVERFLOW_CHECKS=true \
    cargo build --locked --release -j 3 -p antt -p antt-core
)
export ANTT="$CARGO_TARGET_DIR/release/antt"
```

## Check the mathematical statement

Both AnTT kernels accepted the split theorem with the `nat` extension.
The second checker reported no axioms. For a negative control, change
`fill n` to `n / 2` in a scratch copy and check again with a fresh cache.
AnTT rejected this version at `n = 1` because both halves would be zero.

```bash
(
  cd "$here/model"
  export ANTT_CACHE_DIR="$(mktemp -d "$run/model.XXXXXXXX")"
  "$ANTT" check src
  "$CARGO_TARGET_DIR/release/antt-core" --allow-native-ext nat \
    --show matcher.split_policy "$ANTT_CACHE_DIR"
)
```

## Compile and run the embedded checks

```bash
rattle="$run/source/rattle"
printf 'core %s/core/lib.rt\napp %s/app/main.rt core\n' \
  "$here" "$here" > "$run/crates"
export WORK="$run/stage-work" ANTT_CACHE_DIR="$run/stage-cache"
mkdir "$ANTT_CACHE_DIR"
JOBS=2 JOB_MEMORY=2 bash "$rattle/reference/stage0/stage0.sh" \
  --unproved "$run/crates" "$run/fill"
timeout 10s env -i "$run/fill"
```

`JOB_MEMORY` limits parallel batches only. A serial step can use more.
Keep sources fixed until the build finishes. Use fresh work and cache
directories before rebuilding.

**Negative control.** In a scratch copy of `app/main.rt`, replace
`remaining / 2 + remaining % 2` with `remaining / 2` and rebuild.
Expect status 3. The first two examples still pass, but rounding down
would fill 500 of 1,001 shares when the rule requires 501.
