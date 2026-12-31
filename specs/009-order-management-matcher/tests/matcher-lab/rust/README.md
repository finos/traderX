# Rust control and Kani check

From this directory, use Rust 1.73 or later. The normal build needs no crates.

```sh
out="$(mktemp -d)"
rustc --edition=2021 --test fill.rs -o "$out/tests"
"$out/tests"
rustc --edition=2021 -O fill.rs -o "$out/fill"
printf '999 1000\n1000 1000\n1001 1000\n2147483647 1000\n' | "$out/fill"
python3 ../check.py "$out/fill"
```

The expected fills are 999, 500, 501 and 1073741824. The [shared
exercise](../README.md) should report zero mismatches.

## Check all positive signed 32-bit input pairs

With [Kani](https://model-checking.github.io/kani/getting-started.html)
installed, run the following from this directory.

```sh
kani --output-format terse fill.rs --harness exact_fill_policy
```

The harness calls the same `fill_quantity` as the CLI. It checks the bounds,
conservation and exact policy. For a split, the fill and quantity left must
be equal or the fill must exceed the quantity left by one. This specification
is independent of the implementation's ceiling division. The check covers
only this arithmetic on eligible orders. Parsing, eligibility, persistence,
concurrency and trade submission are outside its scope.

## Try a weak specification

In a scratch copy, replace `remaining.div_ceil(2)` with `1`. Remove the final
`if`/`else` block from the harness, leaving the bounds and conservation checks.
Kani accepts this faulty implementation. Restore the block and run Kani again.
For example, with 1001 shares remaining and threshold 1000, a one-share fill
leaves 1000 shares. The total is correct, yet the required fill is 501.

On Linux x86-64, the ordinary tests passed with rustc 1.101.0. Kani 0.69.0
with CBMC 6.11.0 verified the intact rule and rejected three separate edits
to the implementation with the full specification in place.

| Implementation change | Example input | Incorrect fill | Expected |
| --- | --- | ---: | ---: |
| Compare with `<=` | `1000 1000` | 1000 | 500 |
| Round down | `1001 1000` | 500 | 501 |
| Fill one share on a split | `1001 1000` | 1 | 501 |
