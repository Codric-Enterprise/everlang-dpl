"""The reason-code registry cannot drift from its spec.

spec/reason_codes.tsv is the registry (mirrored from the Ever monorepo, where
the same file is the source of truth for every layer). everconf.reasons.REASONS
must hold the same codes, kinds and meanings.
"""

import csv
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from everconf.reasons import REASONS  # noqa: E402

SPEC = os.path.join(HERE, "..", "spec", "reason_codes.tsv")

REQUIRED_UNKNOWN = {"MISSING_INPUT", "CONFLICTING_SOURCES", "BELOW_THRESHOLD",
                    "TIMEOUT", "OUT_OF_RANGE", "UNVERIFIED_SOURCE"}


class ReasonRegistry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(SPEC, encoding="utf-8", newline="") as f:
            cls.rows = list(csv.DictReader(f, delimiter="\t"))
        cls.spec = {r["code"]: (r["kind"], r["meaning"]) for r in cls.rows}

    def test_spec_rows_are_complete_and_unique(self):
        for r in self.rows:
            self.assertTrue(r["code"] and r["kind"] and r["meaning"], r)
        self.assertEqual(len(self.spec), len(self.rows), "duplicate code in the spec")

    def test_every_kind_is_unknown_or_note(self):
        for code, (kind, _) in self.spec.items():
            self.assertIn(kind, ("unknown", "note"), code)

    def test_required_unknown_codes_exist(self):
        unknown = {c for c, (k, _) in self.spec.items() if k == "unknown"}
        self.assertLessEqual(REQUIRED_UNKNOWN, unknown)

    def test_everconf_matches_the_spec_exactly(self):
        self.assertEqual(set(REASONS), set(self.spec))
        for code, entry in self.spec.items():
            with self.subTest(code=code):
                self.assertEqual(tuple(REASONS[code]), entry)


if __name__ == "__main__":
    unittest.main(verbosity=1)
