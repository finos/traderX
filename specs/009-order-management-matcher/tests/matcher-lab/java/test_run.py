import unittest

from run import SOURCE, assignment


class ProbeTest(unittest.TestCase):
    def test_only_control_changes_rounding(self):
        source = SOURCE.read_text(encoding="utf-8")
        original = assignment(source)
        self.assertIn(original, source)
        self.assertEqual(assignment(source, ceil_div=True),
                         original.replace("(remaining + 1) / 2", "Math.ceilDiv(remaining, 2)"))

    def test_missing_or_ambiguous_source(self):
        source = SOURCE.read_text(encoding="utf-8")
        for changed in (source + source, source.replace("int remaining =", "long remaining ="),
                        source.replace("orderMutationLock.lock();", "")):
            with self.assertRaises(SystemExit):
                assignment(changed)

    def test_revised_arithmetic_is_reported_verbatim(self):
        source = SOURCE.read_text(encoding="utf-8").replace("(remaining + 1) / 2", "remaining / 2")
        self.assertIn("remaining / 2", assignment(source))
        with self.assertRaisesRegex(SystemExit, "rounding expression changed"):
            assignment(source, ceil_div=True)


if __name__ == "__main__":
    unittest.main()
