import subprocess
import sys
import unittest
from pathlib import Path

from check import MAX_QUANTITY, cases, compare, expected_fill


class CheckTest(unittest.TestCase):
    def test_reviewed_fixtures(self):
        # These values are fixed independently of the mathematical oracle.
        fixtures = [
            (1, 1, 1), (2, 1, 1), (2, 3, 2), (8, 8, 4), (9, 8, 5),
            (999, 1000, 999), (1000, 1000, 500), (1001, 1000, 501),
            (1201, 1000, 601), (2147483646, 2147483647, 2147483646),
            (2147483647, 1000, 1073741824), (2147483647, 2147483647, 1073741824),
        ]
        inputs = set(cases())
        for r, t, fill in fixtures:
            with self.subTest(remaining=r, threshold=t):
                self.assertIn((r, t), inputs)
                self.assertEqual(expected_fill(r, t), fill)
        for r, t in inputs:
            self.assertTrue(1 <= r <= MAX_QUANTITY and 1 <= t <= MAX_QUANTITY)
            self.assertTrue(1 <= expected_fill(r, t) <= r)

    def test_rejects_faults_that_preserve_quantity(self):
        mutants = {
            "floor": lambda r, t: r if r < t else max(1, r // 2),
            "inclusive": lambda r, t: r if r <= t else (r + 1) // 2,
            "always_one": lambda r, t: 1,
        }
        pairs = cases()
        for name, policy in mutants.items():
            with self.subTest(policy=name):
                fills = [policy(r, t) for r, t in pairs]
                self.assertTrue(all(1 <= f <= r for (r, _), f in zip(pairs, fills)))
                result = compare(pairs, "".join(f"{n}\n" for n in fills))
                self.assertGreater(result["mismatches"], 0)

    def test_malformed_output_fails(self):
        for output in ("", "1\n2\n", "1.0", "-1", "1 extra", "１"):
            with self.subTest(output=output), self.assertRaises(ValueError):
                compare([(1, 1)], output)

    def test_command_status(self):
        runner = Path(__file__).with_name("check.py")
        for source, status in [
            ("for row in sys.stdin:\n    r, t = map(int, row.split())\n"
             "    print(r if r < t else r - r // 2)", 0),
            ("for row in sys.stdin: print(1)", 1),
            ("sys.exit(1)", 2),
            ("print(1)", 2),
        ]:
            with self.subTest(source=source):
                result = subprocess.run([sys.executable, str(runner), sys.executable,
                                         "-c", "import sys\n" + source], capture_output=True)
                self.assertEqual(result.returncode, status, result.stderr)


if __name__ == "__main__":
    unittest.main()
