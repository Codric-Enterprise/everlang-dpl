"""Regression checks for the 0.2.1 experiment report (A1..A8) and the tests it
recommended. Tests the theory review already covers (complex results, the ir
skip, self-corroboration) live in test_theory_fixes.py and test_review_fixes.py.
"""

import http.client
import json
import math
import os
import random
import shutil
import sys
import tempfile
import threading
import time
import unittest
from decimal import Decimal
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from everconf import (C, Unknown, MISSING_INPUT, OUT_OF_RANGE, MALFORMED,  # noqa: E402
                      TIMEOUT, CERTAIN, MAX_INT_BITS, agree, corroborate, csum,
                      cmean, mse, sigmoid)
from everconf.adapter import handle, make_server  # noqa: E402
from everconf.profile import (FINANCIAL, AuditLog, Profile, decide,  # noqa: E402
                              record_of, replay)
from everconf.result import auto_notes, to_result  # noqa: E402

T0 = "2026-11-13T03:00:00Z"
FIXTURE = os.path.join(HERE, "fixtures", "replay_portable.jsonl")


class A1SumsAreTheSameOnEveryPython(unittest.TestCase):
    def test_mse_is_version_stable(self):
        # sum() gave ...000.0 on 3.11 and ...000.5 on 3.12+; fsum is exact.
        r = mse([C(1e8), C(1.0), C(1.0), C(0.0)], [C(0.0)] * 4)
        self.assertEqual(r.value, 2500000000000000.5)

    def test_mse_of_ints_stays_exact(self):
        self.assertEqual(mse([C(3), C(5)], [C(0), C(0)]).value, 17)
        self.assertEqual(mse([C(Fraction(1, 3))], [C(0)]).value, Fraction(1, 9))

    def test_csum_of_floats_is_correctly_rounded(self):
        # fsum rounds once, at the end, on every Python: 1e16 + 1 + 1 is exact.
        # (Left to right it would round twice and lose both 1s.)
        self.assertEqual(csum([C(1e16), C(1.0), C(1.0)]).value, 1e16 + 2)
        self.assertEqual(csum([C(0.1), C(0.2), C(0.3)]).value, 0.6)

    def test_cmean_of_floats_is_correctly_rounded(self):
        self.assertEqual(cmean([C(0.1), C(0.2), C(0.3)]).value, 0.6 / 3)

    def test_csum_of_ints_stays_exact(self):
        big = 2 ** 70
        r = csum([C(big), C(1), C(-big)])
        self.assertEqual((r.value, type(r.value)), (1, int))

    def test_csum_float_overflow_is_unknown(self):
        r = csum([C(1e308), C(1e308)])
        self.assertIsInstance(r, Unknown)
        self.assertEqual(r.code, OUT_OF_RANGE)

    def test_csum_of_strings_is_malformed(self):
        self.assertEqual(csum([C("a"), C("b")]).code, MALFORMED)

    def test_replay_portable_fixture(self):
        report = replay(FIXTURE)
        self.assertEqual(report["records"], 44)
        self.assertEqual(report["mismatches"], [])


class A2ComplexCannotGoNonFinite(unittest.TestCase):
    def test_chained_complex_overflow_is_unknown(self):
        r = C(1j) * C(1e308) * C(1e308)
        self.assertIsInstance(r, Unknown)
        self.assertEqual(r.code, OUT_OF_RANGE)

    def test_complex_value_rejected(self):
        with self.assertRaises(ValueError):
            C(complex("nan+nanj"))


    def test_the_reported_chain_is_unknown(self):
        # C(-1) ** 0.5 used to give 1j; times 1e308 twice it became (inf+infj).
        r = (C(-1) ** 0.5) * C(1e308) * C(1e308)
        self.assertIsInstance(r, Unknown)
        self.assertEqual(r.code, OUT_OF_RANGE)
        self.assertIn("not a real number", r.reason)

    def test_real_inputs_never_give_a_complex_value(self):
        bases = [-8, -1, -0.5, Fraction(-1, 2), Fraction(-27), -1e-300, -1e300]
        exps = [0.5, 1 / 3, -0.5, Fraction(1, 2), Fraction(2, 3), 2.5]
        for b in bases:
            for e in exps:
                with self.subTest(base=b, exp=e):
                    tries = [C(b) ** C(e)]
                    if isinstance(e, float):
                        tries.append(C(b) ** e)     # raw floats are lifted;
                    if not isinstance(b, Fraction):
                        tries.append(b ** C(e))     # raw Fractions must be wrapped
                    for r in tries:
                        self.assertNotIsInstance(getattr(r, "value", None), complex)
                        if isinstance(r, Unknown):
                            self.assertEqual(r.code, OUT_OF_RANGE)

    def test_aggregates_of_complex_never_go_non_finite(self):
        z = C(complex(0, 1e308))
        for r in (csum([z, z]), cmean([z, z]), mse([C(complex(1e200, 1e200))], [C(0)])):
            with self.subTest(result=r):
                self.assertIsInstance(r, Unknown)
                self.assertEqual(r.code, OUT_OF_RANGE)

    def test_finite_complex_aggregates_are_kept(self):
        self.assertEqual(csum([C(1j), C(2j)]).value, 3j)
        self.assertEqual(mse([C(1j)], [C(0)]).value, -1)

    def test_sigmoid_of_complex_is_malformed(self):
        self.assertEqual(sigmoid(C(1j)).code, MALFORMED)

    def test_a_complex_value_cannot_reach_json(self):
        with self.assertRaises(TypeError):
            to_result(C(1j), notes=[("DERIVED", "x")])


class A3NoWrapping(unittest.TestCase):
    def test_c_rejects_c_value(self):
        with self.assertRaisesRegex(TypeError, r"Use the C itself.*x\.confidence"):
            C(C(5, 10))

    def test_c_rejects_unknown_value(self):
        with self.assertRaisesRegex(TypeError, r"hide the Unknown.*Use the Unknown itself"):
            C(Unknown(MISSING_INPUT, "x"))

    def test_wrapping_is_refused_with_any_confidence_or_stamp(self):
        for inner in (C(5, 10, source="feed", at=T0), Unknown(MISSING_INPUT, "x")):
            with self.subTest(inner=inner):
                with self.assertRaises(TypeError):
                    C(inner, 0, source="s", at=T0)

    def test_restating_a_c_keeps_its_confidence(self):
        x = C(5, 10, source="feed", at=T0)
        self.assertEqual(C(x.value, x.confidence, source=x.source, at=x.at).confidence, 10)


class A4Decimal(unittest.TestCase):
    def test_decimal_nan_rejected(self):
        for bad in ("NaN", "sNaN", "Infinity", "-Infinity"):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    C(Decimal(bad))

    def test_decimal_errors_are_unknown(self):
        self.assertEqual((C(Decimal(1)) / C(Decimal(0))).code, OUT_OF_RANGE)
        self.assertEqual((C(Decimal(-1)) ** C(Decimal("0.5"))).code, OUT_OF_RANGE)

    def test_finite_decimals_still_work(self):
        self.assertEqual((C(Decimal("0.1")) + C(Decimal("0.2"))).value, Decimal("0.3"))


class A5SizeBounds(unittest.TestCase):
    def _fast(self, f):
        t = time.perf_counter()
        r = f()
        self.assertLess(time.perf_counter() - t, 1.0)
        return r

    def test_huge_pow_is_unknown(self):
        for f in (lambda: C(3) ** C(10 ** 8), lambda: 3 ** C(10 ** 8),
                  lambda: C(Fraction(3, 2)) ** C(10 ** 8), lambda: C(-33) ** C(2 ** 62)):
            r = self._fast(f)
            self.assertEqual(r.code, OUT_OF_RANGE)

    def test_a_whole_fraction_exponent_is_bounded_too(self):
        # Fraction(n, 1) is raised exactly, like the int n, so it needs the
        # same bound; it hung before 0.2.1.
        for f in (lambda: C(Fraction(3)) ** C(Fraction(10 ** 8)),
                  lambda: C(3) ** C(Fraction(10 ** 8)),
                  lambda: C(Fraction(-7, 3)) ** C(Fraction(10 ** 8))):
            self.assertEqual(self._fast(f).code, OUT_OF_RANGE)
        self.assertEqual((C(Fraction(2)) ** C(Fraction(10))).value, 1024)

    def test_decimal_and_float_powers_overflow_to_unknown(self):
        for f in (lambda: C(Decimal(3)) ** C(10 ** 8), lambda: C(2.0) ** C(10 ** 8)):
            self.assertEqual(self._fast(f).code, OUT_OF_RANGE)

    def test_bytes_and_tuple_repeats_are_bounded(self):
        for f in (lambda: C(b"ab") * C(10 ** 8), lambda: C((1, 2)) * C(10 ** 8)):
            self.assertEqual(self._fast(f).code, OUT_OF_RANGE)
        self.assertEqual((C("ab") * 3).value, "ababab")

    def test_str_repeat_huge_is_unknown(self):
        for f in (lambda: C("a") * C(2 ** 62), lambda: 2 ** 62 * C("a"),
                  lambda: C([1]) * C(10 ** 9)):
            self.assertTrue(self._fast(f).is_unknown)

    def test_repeated_squaring_stops_at_the_bound(self):
        x = C(3)
        for _ in range(40):
            x = x * x
        self.assertEqual(x.code, OUT_OF_RANGE)

    def test_combining_an_unknown_with_itself_does_not_double_its_chain(self):
        u = Unknown(TIMEOUT, "slow")
        for _ in range(60):
            u = u * u
        self.assertEqual(len(u.chain), 60)

    def test_ordinary_powers_still_work(self):
        self.assertEqual((C(2) ** 100).value, 2 ** 100)
        self.assertEqual((C(2) ** -1).value, 0.5)
        self.assertEqual((C("ab") * 3).value, "ababab")


class A6LargeInts(unittest.TestCase):
    def test_an_int_past_the_bound_is_refused(self):
        with self.assertRaises(ValueError):
            C(10 ** 5000)

    def test_the_largest_int_prints_and_serialises(self):
        big = C(2 ** MAX_INT_BITS - 1)
        self.assertIsInstance(repr(big), str)
        json.dumps(to_result(big, notes=[("DERIVED", "x")]))
        self.assertEqual(agree(big, C(1)).code, "CONFLICTING_SOURCES")

    def test_repr_is_whole_and_a_reason_is_short(self):
        big = C(10 ** 4000)
        self.assertEqual(repr(big), f"C({10 ** 4000}, confidence=256)")
        reason = agree(big, C(1)).reason
        self.assertLess(len(reason), 300)
        self.assertIn("4001 characters", reason)

    def test_repr_survives_a_lowered_digit_limit(self):
        if not hasattr(sys, "set_int_max_str_digits"):
            self.skipTest("this Python has no int digit limit")
        old = sys.get_int_max_str_digits()
        sys.set_int_max_str_digits(640)
        try:
            self.assertIn("too long to print", repr(C(10 ** 1000)))
            self.assertEqual(agree(C(10 ** 1000), C(1)).code, "CONFLICTING_SOURCES")
        finally:
            sys.set_int_max_str_digits(old)

    def test_a_result_past_the_bound_is_unknown(self):
        self.assertEqual((C(2 ** (MAX_INT_BITS - 1)) * 4).code, OUT_OF_RANGE)

    def test_a_huge_int_in_decide_inputs_is_refused_clearly(self):
        with self.assertRaises(ValueError):
            decide(FINANCIAL, "x", at=T0, computation="value",
                   inputs={"value": record_of(C(1, 256, source="f", at=T0)),
                           "note": 10 ** 5000})


class A7Adapter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = make_server("127.0.0.1", 0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _raw(self, body: bytes, path="/wrap", length=None):
        host, port = self.server.server_address
        conn = http.client.HTTPConnection(host, port, timeout=10)
        try:
            conn.putrequest("POST", path)
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(len(body)) if length is None else length)
            conn.endheaders()
            conn.send(body)
            r = conn.getresponse()
            return r.status, json.loads(r.read())
        finally:
            conn.close()

    def _body(self, model_value: str) -> bytes:
        return ('{"kind":"clause","document":"x","answer":{"summary":"s",'
                '"extra":' + model_value + '}}').encode()

    def _assert_malformed(self, status, reply, want=400):
        self.assertEqual(status, want)
        self.assertEqual(reply["overall"]["state"], "unknown")
        self.assertEqual(reply["overall"]["reasons"][0]["code"], MALFORMED)

    def test_adapter_nan_body_gets_reply(self):
        for v in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(value=v):
                self._assert_malformed(*self._raw(self._body(v)))

    def test_adapter_huge_int_gets_reply(self):
        # 5000 digits is past Python's own limit; 4250 digits is under it but
        # past MAX_INT_BITS. Both are refused the same way on every Python.
        for digits in (5000, 4250):
            with self.subTest(digits=digits):
                self._assert_malformed(*self._raw(self._body("1" * digits)))

    def test_adapter_overflowing_float_gets_reply(self):
        for v in ("1e400", "-1e400"):
            with self.subTest(value=v):
                self._assert_malformed(*self._raw(self._body(v)))

    def test_adapter_bad_utf8_gets_reply(self):
        self._assert_malformed(*self._raw(b'{"kind":"\xff\xff"}'))

    def test_adapter_still_scores_ordinary_numbers(self):
        status, reply = self._raw(self._body("[1, 2.5, -3e10, 12345678901234567890]"))
        self.assertEqual(status, 200)

    def test_adapter_deep_json_gets_reply(self):
        self._assert_malformed(*self._raw(b"[" * 100_000 + b"]" * 100_000))

    def test_adapter_bad_content_length(self):
        status, reply = self._raw(b"{}", length="abc")
        self._assert_malformed(status, reply)
        self.assertEqual(reply["overall"]["reasons"][0]["reason"], "bad Content-Length")

    def test_adapter_unknown_post_route(self):
        self._assert_malformed(*self._raw(b"{}", path="/nope"), want=404)

    def test_handle_never_returns_nan_or_a_huge_int(self):
        status, reply = handle({"kind": "clause", "document": "x",
                                "answer": {"summary": "s", "extra": [float("nan"), 10 ** 5000]}})
        json.dumps(reply, allow_nan=False)


class A8ReplayReports(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="everconf-replay-")
        self.path = os.path.join(self.dir, "log.jsonl")
        log = AuditLog(self.path)
        log.append(decide(FINANCIAL, "settle", at=T0, computation="value",
                          inputs={"value": record_of(C(1, 256, source="f", at=T0))}))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _first(self) -> dict:
        with open(self.path, encoding="utf-8") as f:
            return json.loads(f.read().splitlines()[0])

    def _add(self, line: str):
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def test_replay_reports_bad_line(self):
        self._add("{not json")
        report = replay(self.path)
        self.assertEqual(report["records"], 2)
        self.assertIn((2, "not valid JSON"), report["mismatches"])

    def test_replay_reports_an_unknown_computation(self):
        e = self._first()
        e.update(seq=2, computation="nope")
        self._add(json.dumps(e))
        self.assertEqual(replay(self.path)["mismatches"],
                         [(2, "cannot be recomputed (ValueError)")])

    def test_replay_reports_missing_inputs(self):
        e = self._first()
        del e["inputs"]
        e["seq"] = 2
        self._add(json.dumps(e))
        self.assertEqual(replay(self.path)["mismatches"],
                         [(2, "cannot be recomputed (KeyError)")])


class RecommendedCoverage(unittest.TestCase):
    """The experiment report's remaining recommended tests (17-25)."""

    def test_mse_sum_overflow_is_unknown(self):
        self.assertEqual(mse([C(1.3e154)] * 2, [C(0)] * 2).code, OUT_OF_RANGE)

    def test_sigmoid_str_is_malformed(self):
        self.assertEqual(sigmoid("x").code, MALFORMED)

    def test_auto_notes_corroborated(self):
        x = corroborate(C(1, 200, source="a"), C(1, 200, source="b"))
        self.assertEqual(auto_notes(x)[0][0], "CORROBORATED")

    def test_profile_rejects_bad_threshold(self):
        with self.assertRaises(ValueError):
            Profile("p", True, threshold=300)
        for bad in (True, 128.5, "128"):
            with self.subTest(threshold=bad):
                with self.assertRaises(TypeError):
                    Profile("p", True, threshold=bad)

    def test_unknown_chain_rejects_empty_step(self):
        with self.assertRaises(ValueError):
            Unknown(MISSING_INPUT, "x", chain=[""])

    def test_unknown_chain_rejects_bare_string(self):
        with self.assertRaises(TypeError):
            Unknown(MISSING_INPUT, "x", chain="abc")

    def test_c_eq_non_c(self):
        self.assertIs(C(5) == 5, False)
        self.assertIs(5 == C(5), False)

    def test_hash_consistent_with_eq(self):
        self.assertEqual(hash(C(1)), hash(C(True)))
        u1 = Unknown(TIMEOUT, "slow", chain=["a"])
        u2 = Unknown(TIMEOUT, "slow", chain=["b"])
        self.assertEqual(hash(u1), hash(u2))
        self.assertNotEqual(u1, u2)

    def test_comparisons_are_confidence_tracked(self):
        a, b = C(1, 200), C(2, 150)
        for op, want in (("lt", True), ("gt", False), ("le", True),
                         ("ge", False), ("eq", False), ("ne", True)):
            with self.subTest(op=op):
                r = getattr(a, op)(b)
                self.assertEqual((r.value, r.confidence), (want, 150))


class SeededFuzzInvariants(unittest.TestCase):
    """A seeded port of the experiment's fuzzer (fixed seeds, ~2k steps)."""

    OPS = ("add", "sub", "mul", "div", "pow", "neg",
           "lt", "gt", "le", "ge", "eq", "ne", "radd", "rmul", "rsub")

    def _leaf(self, rng):
        roll = rng.random()
        if roll < 0.08:
            return Unknown(rng.choice([MISSING_INPUT, TIMEOUT]), "fuzz gap")
        v = rng.choice([0, 1, -1, 2, 7, -3, 0.5, -0.0, 1e300, -1e300, 1e-300,
                        2 ** 62, True, False, 3.25, 10 ** 20])
        return C(v, rng.randint(0, CERTAIN), source=f"s{rng.randint(0, 3)}", at=T0)

    def _apply(self, op, a, b):
        return {
            "add": lambda: a + b, "sub": lambda: a - b, "mul": lambda: a * b,
            "div": lambda: a / b, "pow": lambda: a ** b, "neg": lambda: -a,
            "lt": lambda: a.lt(b), "gt": lambda: a.gt(b), "le": lambda: a.le(b),
            "ge": lambda: a.ge(b), "eq": lambda: a.eq(b), "ne": lambda: a.ne(b),
            "radd": lambda: (b.value if isinstance(b, C) and not isinstance(b.value, bool)
                             and isinstance(b.value, int) else 3) + a,
            "rmul": lambda: 2 * a, "rsub": lambda: 5 - a,
        }[op]()

    def test_fuzz_invariants_seeded(self):
        steps = 0
        for seed in range(40):
            rng = random.Random(seed)
            pool = [self._leaf(rng) for _ in range(6)]
            for _ in range(50):
                a, b = rng.choice(pool), rng.choice(pool)
                op = rng.choice(self.OPS)
                r = self._apply(op, a, b)
                steps += 1
                operands = [a] if op in ("neg", "radd", "rmul", "rsub") else [a, b]
                unknowns = [x for x in operands if isinstance(x, Unknown)]
                if unknowns:
                    self.assertIsInstance(r, Unknown)
                    self.assertEqual((r.code, r.reason), (unknowns[0].code, unknowns[0].reason))
                    continue
                if isinstance(r, Unknown):
                    self.assertEqual(r.confidence, 0)
                    continue
                self.assertIsInstance(r.confidence, int)
                self.assertTrue(0 <= r.confidence <= min(x.confidence for x in operands))
                self.assertNotIsInstance(r.value, complex)
                if isinstance(r.value, float):
                    self.assertTrue(math.isfinite(r.value))
                if isinstance(r.value, int):
                    self.assertLessEqual(r.value.bit_length(), MAX_INT_BITS)
                json.loads(json.dumps(to_result(r, notes=[("DERIVED", "fuzz")]),
                                      allow_nan=False))
                pool.append(r)
        self.assertGreaterEqual(steps, 2000)


if __name__ == "__main__":
    unittest.main(verbosity=1)
