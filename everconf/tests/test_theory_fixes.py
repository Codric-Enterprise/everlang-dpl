"""Regression checks for the 0.2.1 review of the confidence algebra.

The ids (M1..M4, S1..S5) are the findings in the theoretical review of
the confidence model. Every finding has at least one test here that fails on
0.2.0; the rest pin behaviour the fix must not change.
"""

import copy
import os
import pickle
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from everconf import (C, Unknown, INTAKE, AGREE, CERTAIN, MISSING_INPUT,  # noqa: E402
                      TIMEOUT, OUT_OF_RANGE, CONFLICTING_SOURCES, csum, cmean,
                      corroborate, agree)
from everconf.result import to_result, provenance  # noqa: E402
from everconf.profile import (DEFAULT, FINANCIAL, AuditLog, decide,  # noqa: E402
                              record_of, from_record)

T0 = "2026-11-13T03:00:00Z"
DEEP = 5000          # well past the default recursion limit of 1000


def _has_null(v):
    if v is None:
        return True
    if isinstance(v, dict):
        return any(_has_null(x) for x in v.values())
    if isinstance(v, list):
        return any(_has_null(x) for x in v)
    return False


class M1DeepDerivations(unittest.TestCase):
    def test_to_result_of_a_long_sum_does_not_recurse(self):
        r = to_result(csum([C(1)] * DEEP), notes=[("DERIVED", "x")])
        self.assertEqual(r["value"], DEEP)
        # the one shared C(1) (reported once), then the single sum step
        self.assertEqual([p["step"] for p in r["provenance"]], ["input", "sum"])

    def test_a_loop_of_additions_serialises(self):
        x = C(0, 200, source="feed", at=T0)
        for _ in range(DEEP):
            x = x + 1
        r = to_result(x, notes=[("DERIVED", "x")])
        self.assertEqual((r["value"], r["score"]), (DEEP, 200))
        self.assertEqual(r["provenance"][0]["source"], "feed")

    def test_provenance_order_is_inputs_first_left_to_right(self):
        a = C(1, 200, source="a", at=T0)
        b = C(2, 200, source="b", at=T0)
        s = (a + b) * a
        self.assertEqual([p["step"] for p in provenance(s)], ["input", "input", "add", "mul"])
        self.assertEqual([p["source"] for p in provenance(s)][:2], ["a", "b"])

    def test_decide_on_a_long_csum_records_a_decision(self):
        items = [record_of(C(1, 256, source="feed", at=T0))] * 1500
        d = decide(FINANCIAL, "settle", at=T0, computation="csum", inputs={"items": items})
        self.assertEqual(d.outcome, "ALLOW")


class M2SelfCorroboration(unittest.TestCase):
    def test_the_same_object_twice_does_not_lift(self):
        x = C(5, INTAKE, source="price API")
        self.assertEqual(corroborate(x, x).confidence, INTAKE)

    def test_two_reads_from_the_same_named_source_do_not_lift(self):
        a = C(5, 150, source="price API", at=T0)
        b = C(5, 150, source="price API", at="2026-11-13T04:00:00Z")
        self.assertEqual(corroborate(a, b).confidence, 150)

    def test_two_independent_sources_still_lift(self):
        a = C(5, INTAKE, source="feed A")
        b = C(5, INTAKE, source="feed B")
        self.assertEqual(corroborate(a, b).confidence, AGREE)

    def test_two_literals_still_corroborate(self):
        self.assertEqual(corroborate(C(5), C(5)).confidence, CERTAIN)

    def test_self_corroboration_through_the_profile_does_not_allow(self):
        r = record_of(C(5, INTAKE, source="price API"))
        alone = decide(DEFAULT, "pay", at=T0, computation="value", inputs={"value": r})
        twice = decide(DEFAULT, "pay", at=T0, computation="corroborate",
                       inputs={"a": r, "b": r})
        self.assertEqual(twice.outcome, alone.outcome)
        self.assertNotEqual(twice.outcome, "ALLOW")


class M3SourceAndTimeAreStrings(unittest.TestCase):
    def test_none_at_is_refused(self):
        with self.assertRaises(TypeError):
            C(1, at=None)

    def test_none_source_is_refused(self):
        with self.assertRaises(TypeError):
            C(1, source=None)

    def test_empty_and_non_string_stamps_are_refused(self):
        for bad in ("", "   ", 0, 2026, b"2026"):
            with self.subTest(at=bad):
                with self.assertRaises(TypeError):
                    C(1, at=bad)
            with self.subTest(source=bad):
                with self.assertRaises(TypeError):
                    C(1, source=bad)

    def test_no_null_reaches_the_result_or_the_audit_log(self):
        x = C(1, 256, source="feed", at=T0) + C(2, 256, source="feed", at=T0)
        self.assertFalse(_has_null(to_result(x, notes=[("DERIVED", "x")])))
        d = tempfile.mkdtemp(prefix="everconf-m3-")
        try:
            log = AuditLog(os.path.join(d, "log.jsonl"))
            log.append(decide(FINANCIAL, "settle", at=T0, computation="value",
                              inputs={"value": record_of(x)}))
            with open(os.path.join(d, "log.jsonl"), encoding="utf-8") as f:
                self.assertNotIn("null", f.read())
        finally:
            shutil.rmtree(d, ignore_errors=True)


class M4ComplexResults(unittest.TestCase):
    def test_a_real_root_of_a_negative_is_unknown(self):
        r = C(-1) ** 0.5
        self.assertIsInstance(r, Unknown)
        self.assertEqual(r.code, OUT_OF_RANGE)

    def test_a_reflected_complex_result_is_unknown(self):
        r = (-8) ** C(1 / 3)
        self.assertIsInstance(r, Unknown)
        self.assertEqual(r.code, OUT_OF_RANGE)

    def test_to_result_of_a_fractional_power_of_a_negative_serialises(self):
        r = to_result(C(-8) ** (1 / 3), notes=[("DERIVED", "x")])
        self.assertEqual(r["state"], "unknown")
        self.assertEqual(r["reasons"][0]["code"], OUT_OF_RANGE)

    def test_non_finite_complex_values_are_refused(self):
        for bad in (complex("nan"), complex("inf"), complex(1, float("nan"))):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    C(bad)

    def test_complex_arithmetic_on_complex_inputs_is_kept(self):
        self.assertEqual((C(1j) * C(1j)).value, -1)

    def test_a_non_finite_complex_result_is_unknown(self):
        r = C(complex(1e308, 1e308)) * 10
        self.assertIsInstance(r, Unknown)
        self.assertEqual(r.code, OUT_OF_RANGE)


class S1PoisonedSumIsLinear(unittest.TestCase):
    def test_a_poisoned_sum_does_not_grow_its_chain_per_element(self):
        r = csum([Unknown(TIMEOUT, "slow")] + [C(1)] * 8000)
        self.assertIsInstance(r, Unknown)
        self.assertEqual(r.chain, ("sum: poisoned by TIMEOUT",))

    def test_every_later_unknown_is_still_kept(self):
        r = csum([C(1), Unknown(TIMEOUT, "slow"), C(2), Unknown(MISSING_INPUT, "gap"), C(3)])
        self.assertEqual(r.code, TIMEOUT)
        self.assertTrue(any("MISSING_INPUT" in s and "gap" in s for s in r.chain))

    def test_a_none_after_the_poison_still_raises(self):
        with self.assertRaises(TypeError):
            csum([Unknown(TIMEOUT, "slow"), C(1), None])

    def test_a_poisoned_mean_is_unknown(self):
        r = cmean([Unknown(TIMEOUT, "slow")] + [C(1)] * 8000)
        self.assertEqual(r.code, TIMEOUT)
        self.assertLess(len(r.chain), 5)


class S5AggregatesCoercePlainNumbers(unittest.TestCase):
    def test_corroborate_takes_plain_numbers(self):
        self.assertEqual(corroborate(5, 5).value, 5)
        self.assertEqual(corroborate(5, C(5, INTAKE, source="feed")).confidence, AGREE)

    def test_agree_takes_plain_numbers(self):
        self.assertEqual(agree(5, C(5, 200)).confidence, 200)
        self.assertEqual(agree(5, 6).code, CONFLICTING_SOURCES)

    def test_none_is_still_refused(self):
        with self.assertRaises(TypeError):
            corroborate(None, C(1))
        with self.assertRaises(TypeError):
            agree(C(1), None)


class S4ValuesAreImmutable(unittest.TestCase):
    def test_a_c_cannot_be_changed(self):
        c = C(5, 120, source="feed", at=T0)
        for name, new in (("confidence", 999), ("value", None), ("source", "x"),
                          ("at", "y"), ("_op", "corroborate"), ("_inputs", ())):
            with self.subTest(field=name):
                with self.assertRaises(AttributeError):
                    setattr(c, name, new)
        with self.assertRaises(AttributeError):
            del c.value
        self.assertEqual((c.value, c.confidence, c.source, c.at), (5, 120, "feed", T0))

    def test_an_unknown_cannot_be_changed(self):
        u = Unknown(MISSING_INPUT, "gap")
        for name in ("code", "reason", "chain", "confidence"):
            with self.subTest(field=name):
                with self.assertRaises(AttributeError):
                    setattr(u, name, "x")

    def test_values_still_copy_and_pickle(self):
        a = C(5, 120, source="feed", at=T0)
        x = corroborate(a, C(5, 200, source="other", at=T0))
        u = Unknown(TIMEOUT, "slow", chain=["add: poisoned by TIMEOUT"])
        for v in (a, x, u):
            with self.subTest(value=v):
                for twin in (copy.copy(v), copy.deepcopy(v), pickle.loads(pickle.dumps(v))):
                    self.assertEqual(twin, v)
                    self.assertEqual(twin.confidence, v.confidence)
        back = pickle.loads(pickle.dumps(x))
        self.assertEqual((back._op, back.source, back.at), (x._op, x.source, x.at))
        self.assertEqual(provenance(back), provenance(x))

    def test_a_record_still_restores_its_operation(self):
        x = corroborate(C("x", 120, source="a", at=T0), C("x", 256, source="b", at=T0))
        self.assertEqual(from_record(record_of(x))._op, "corroborate")


class S2LiteralsDoNotEraseTimestamps(unittest.TestCase):
    T1 = "2026-11-13T01:00:00Z"
    T2 = "2026-11-13T02:00:00Z"

    def test_csum_and_cmean_keep_the_latest_stamp(self):
        a = C(1, 200, source="s", at=self.T1)
        b = C(2, 200, source="s", at=self.T2)
        self.assertEqual((a + b).at, self.T2)
        self.assertEqual(csum([a, b]).at, self.T2)
        self.assertEqual(cmean([a, b]).at, self.T2)

    def test_adding_a_literal_keeps_the_stamp(self):
        a = C(1, 200, source="s", at=self.T1)
        self.assertEqual((a + 1).at, self.T1)
        self.assertEqual((2 * a).at, self.T1)

    def test_an_unstamped_read_still_erases_it(self):
        a = C(1, 200, source="s", at=self.T1)
        unstamped = C(1, 200, source="other feed")
        self.assertEqual((a + unstamped).at, "not recorded")

    def test_literals_alone_stay_unstamped(self):
        self.assertEqual((C(1) + C(2)).at, "not recorded")

    def test_a_sum_has_no_spurious_seed_step(self):
        a = C(1, 200, source="s", at=self.T1)
        b = C(2, 200, source="s", at=self.T2)
        self.assertEqual([p["step"] for p in provenance(csum([a, b]))],
                         ["input", "input", "sum"])


class S3NonFiniteConfidence(unittest.TestCase):
    def test_nan_and_inf_confidence_raise_one_clear_error(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(confidence=bad):
                with self.assertRaisesRegex(ValueError, "finite number from 0 to 256"):
                    C(1, bad)


if __name__ == "__main__":
    unittest.main(verbosity=1)
