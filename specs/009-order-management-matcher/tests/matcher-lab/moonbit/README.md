# MoonBit fill candidate

`fill.mbt` divides before adding the odd share so the intermediate sum
stays inside the signed 32-bit range. Only the Node adapter handles input
and output.

From the lab directory, run the verified SDK path on Linux with Node 24,
Python 3, Bash, curl, tar and sha256sum.

```sh
bash moonbit/check-sdk.sh
```

The script downloads the [official RC3 WebAssembly compiler](https://github.com/moonbitlang/moonbit-compiler/releases/tag/v1.0.0-rc3%2B59b6157b9),
checks the release digest, builds its JavaScript builtins and compiles
`fill.mbt` to an ES module in a temporary directory. Updating the SDK
requires reviewing the source selection against its `core/builtin/moon.pkg`.
The shared checker measures correctness of the compiled function. It does
not compare compiler speed or service performance.

For developers with an existing MoonBit CLI installation, `moon.pkg`
also declares the JS export `fill`. An alternative local workflow is
`moon build --target js --release` from this directory followed by
`python3 -B ../check.py node run.mjs PATH_TO_EMITTED_MODULE`.
Only the direct SDK workflow was validated here.
