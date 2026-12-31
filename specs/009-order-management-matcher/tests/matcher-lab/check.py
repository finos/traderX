"""Black-box comparison of one eligible automatic fill, independent of transport."""
import json
import random
import subprocess
import sys

MAX_QUANTITY = 2**31 - 1


def expected_fill(remaining, threshold):
    # Unbounded arithmetic. No rounding of money or floating-point division.
    return remaining if remaining < threshold else (remaining + 1) // 2


def cases():
    """Exhaust a small domain, straddle boundaries and sample larger inputs."""
    pairs = {(r, t) for r in range(1, 65) for t in range(1, 65)}
    edges = (1, 2, 3, 998, 999, 1000, 1001, 1002, 1201,
             MAX_QUANTITY - 2, MAX_QUANTITY - 1, MAX_QUANTITY)
    pairs.update((r, t) for r in edges for t in edges)
    rng = random.Random(561)
    for _ in range(2048):
        r = rng.randint(1, MAX_QUANTITY)
        pairs.add((r, rng.randint(1, MAX_QUANTITY)))
        pairs.add((r, r))
    # Show a counterexample at the standard threshold first, if there is one.
    return sorted(pairs, key=lambda pair: (pair[1] != 1000, pair))


def compare(pairs, output):
    rows = output.splitlines()
    if len(rows) != len(pairs):
        raise ValueError(f"expected {len(pairs)} output rows, received {len(rows)}")

    failures = 0
    examples = []
    for i, ((remaining, threshold), raw) in enumerate(zip(pairs, rows), start=1):
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 10:
            raise ValueError(f"expected a decimal fill at row {i}, received {raw[:50]!r}")
        actual = int(raw)
        expected = expected_fill(remaining, threshold)
        if actual != expected:
            failures += 1
            if len(examples) < 5:
                examples.append(dict(remaining=remaining, threshold=threshold,
                                     expected=expected, actual=actual))
    return dict(cases=len(pairs), mismatches=failures, examples=examples)


def main(command):
    if not command:
        print("usage: python3 check.py COMMAND [ARG ...]", file=sys.stderr)
        return 2
    pairs = cases()
    batch = "".join(f"{r} {t}\n" for r, t in pairs)
    try:
        result = subprocess.run(command, input=batch, stdout=subprocess.PIPE,
                                encoding="ascii", timeout=90, check=True)
        report = compare(pairs, result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        print(f"candidate error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return int(report["mismatches"] != 0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
