#!/usr/bin/env python3
"""Execute the state 009 auto-fill assignment in Java source-file mode."""
import argparse
from pathlib import Path
import re
import subprocess
import tempfile


STATE = Path(__file__).resolve().parents[3]
SOURCE = STATE / (
    "generation/runtime-overrides/order-matcher/src/main/java/"
    "finos/traderx/ordermatcher/service/OrderMatcherService.java"
)

DRIVER = """\
import java.io.*;

class FillProbe {
    public static void main(String[] args) throws IOException {
        var input = new BufferedReader(new InputStreamReader(System.in));
        for (String line; (line = input.readLine()) != null;) {
            int separator = line.indexOf(' ');
            int remaining = Integer.parseInt(line.substring(0, separator));
            int fillFullThreshold = Integer.parseInt(line.substring(separator + 1));
            if (remaining <= 0 || fillFullThreshold <= 0) {
                throw new IllegalArgumentException("Expected two positive integers");
            }
            /* ASSIGNMENT */
            System.out.println(fillQty);
        }
    }
}
"""


def assignment(source, *, ceil_div=False):
    # Other paths (market/force-fill) also declare fillQty. Fail on structural drift.
    methods = re.findall(r"^    private void tryAutoFill\([^\n]*\) \{(.*?)^    \}$",
                         source, re.MULTILINE | re.DOTALL)
    if len(methods) != 1 or "private final int fillFullThreshold;" not in source:
        raise SystemExit("Review the matcher lab adapter: auto-fill method or threshold changed")
    matches = re.findall(
        r"^        int remaining = order\.getRemainingQuantity\(\);\s+"
        r"(int fillQty = [^;\n{}]+;)\s+orderMutationLock\.lock\(\);",
        methods[0], re.MULTILINE,
    )
    if len(matches) != 1 or methods[0].count("int fillQty") != 1:
        raise SystemExit("Review the matcher lab adapter: expected one auto-fill assignment")
    statement = matches[0]
    if ceil_div:
        original = "(remaining + 1) / 2"
        if statement.count(original) != 1:
            raise SystemExit("Review the Java control: rounding expression changed")
        statement = statement.replace(original, "Math.ceilDiv(remaining, 2)")
    return statement


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--ceil-div", action="store_true",
                        help="use Math.ceilDiv in the temporary probe only")
    args = parser.parse_args()
    statement = assignment(SOURCE.read_text(encoding="utf-8"), ceil_div=args.ceil_div)
    with tempfile.TemporaryDirectory(prefix="traderx-fill-") as tmp:
        probe = Path(tmp) / "FillProbe.java"
        probe.write_text(DRIVER.replace("/* ASSIGNMENT */", statement), encoding="utf-8")
        return subprocess.run(["java", str(probe)]).returncode


if __name__ == "__main__":
    raise SystemExit(main())
