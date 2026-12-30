"""
everconf — a value that carries how much you can trust it.

    >>> from everconf import C, Unknown, MISSING_INPUT
    >>> total = C(88) + C(76) + Unknown(MISSING_INPUT, "label 3 was never recorded") + C(91)
    >>> total
    UNKNOWN(MISSING_INPUT: label 3 was never recorded)
    >>> total.confidence
    0

Two kinds of result, and nothing else:

* ``C(value, confidence)`` — a real value, with a trust score from 0 to 256.
* ``Unknown(code, reason)`` — no answer exists. It has confidence 0, a
  reason code from the registry in ``reasons.py``, and a human reason. It
  is the only way this library says "there is no answer". Null, None and
  NaN are never returned, and ``C(None)`` raises.

An Unknown poisons everything built from it. Arithmetic, comparison and
aggregates that touch one return an Unknown that keeps the origin code and
reason, plus a chain of the steps it passed through. Nothing is skipped.

    >>> a = C(10, confidence=256)   # you measured this yourself
    >>> b = C(20, confidence=120)   # this one came from an API
    >>> (a + b).confidence
    120

The result can be no more certain than its least certain input. This is
deliberately NOT a statistics library. It is a single int anyone can read at
a glance, because most pipelines don't need a posterior; they need to stop
lying when something is missing.

This is the confidence-value core of Ever, extracted as a library.
"""

from __future__ import annotations

import cmath
import math
from decimal import Decimal
from fractions import Fraction
from functools import reduce
from typing import Any, Callable, Iterable, List, Sequence, Tuple, Union

from .reasons import REASONS, check_unknown_code

__version__ = "0.2.1"

CERTAIN = 256
INTAKE  = 120   # confidence for data you didn't measure yourself: an API
                # response, a file read, a model's answer
AGREE   = 180   # two independent sources that agree on the same passage
FLOOR   = 128   # the default threshold below which a value should not drive
                # an action without corroboration

# Reason codes, re-exported so callers write Unknown(MISSING_INPUT, ...).
MISSING_INPUT       = "MISSING_INPUT"
CONFLICTING_SOURCES = "CONFLICTING_SOURCES"
BELOW_THRESHOLD     = "BELOW_THRESHOLD"
TIMEOUT             = "TIMEOUT"
OUT_OF_RANGE        = "OUT_OF_RANGE"
UNVERIFIED_SOURCE   = "UNVERIFIED_SOURCE"
MALFORMED           = "MALFORMED"

NOT_RECORDED   = "not recorded"    # shown when a value has no timestamp
LITERAL_SOURCE = "literal in code"

# Size bounds. A value past them has no usable answer here: it is refused at
# construction, and an operation that would produce one returns
# Unknown(OUT_OF_RANGE) without computing it.
MAX_INT_BITS = 14_000          # about 4,200 decimal digits: under Python's
                               # 4,300-digit int-to-text limit, so every int a
                               # C holds can be printed and written as JSON
MAX_REPEAT_LEN = 10_000_000    # longest string or sequence `x * n` may build

_NULL_MESSAGE = ("null is not a value. For an answer that does not exist, "
                 "return Unknown(code, reason)")


class LowConfidenceError(Exception):
    """Raised by ``require()`` when a value must not be used for an action.

    Carries the code, the human reason, the confidence it had, and the
    threshold it failed. Catch it the way you'd catch a validation error:
    it means the pipeline correctly refused to act on a guess.
    """

    def __init__(self, message: str, *, code: str, reason: str,
                 confidence: int, threshold: int):
        super().__init__(message)
        self.code = code
        self.reason = reason
        self.confidence = confidence
        self.threshold = threshold


def _check_threshold(min_confidence: int) -> int:
    if isinstance(min_confidence, bool) or not isinstance(min_confidence, int):
        raise TypeError("min_confidence must be an int from 0 to 256")
    if not 0 <= min_confidence <= CERTAIN:
        raise ValueError("min_confidence must be from 0 to 256")
    return min_confidence


# ═══════════════════════════════════════════════
# Unknown — an answer that does not exist
# ═══════════════════════════════════════════════

class Unknown:
    """No answer, with the reason. Confidence is always 0.

    ``code``   one of the Unknown codes in the registry (required)
    ``reason`` a human-readable sentence (required, non-empty)
    ``chain``  the steps it passed through, origin excluded, oldest first

    >>> Unknown(MISSING_INPUT, "no label for row 4")
    UNKNOWN(MISSING_INPUT: no label for row 4)
    """

    __slots__ = ("code", "reason", "chain")

    confidence = 0
    is_unknown = True

    def __init__(self, code: str, reason: str, chain: Iterable[str] = ()):
        check_unknown_code(code)
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("an Unknown needs a non-empty human-readable reason")
        if isinstance(chain, (str, bytes)):
            raise TypeError("chain must be a list of steps, not a single string")
        steps = tuple(chain)
        for step in steps:
            if not isinstance(step, str) or not step:
                raise ValueError("every chain step must be a non-empty string")
        object.__setattr__(self, "code", code)
        object.__setattr__(self, "reason", reason)
        object.__setattr__(self, "chain", steps)

    # An Unknown is fixed once built: its code, reason and chain are the record.
    def __setattr__(self, name, value):
        raise AttributeError("an Unknown cannot be changed after it is built")

    def __delattr__(self, name):
        raise AttributeError("an Unknown cannot be changed after it is built")

    def __reduce__(self):
        return (Unknown, (self.code, self.reason, self.chain))

    def __repr__(self) -> str:
        return f"UNKNOWN({self.code}: {self.reason})"

    __str__ = __repr__

    def __bool__(self) -> bool:
        raise TypeError(
            "UNKNOWN has no truth value. Check `is_unknown` explicitly, "
            "the way you'd check `is None`")

    def __eq__(self, other) -> bool:
        if not isinstance(other, Unknown):
            return NotImplemented
        return (self.code, self.reason, self.chain) == (other.code, other.reason, other.chain)

    def __hash__(self) -> int:
        return hash((self.code, self.reason))

    def to_dict(self) -> dict:
        return {"state": "unknown", "code": self.code,
                "reason": self.reason, "chain": list(self.chain)}

    @classmethod
    def from_dict(cls, d: dict) -> "Unknown":
        if d.get("state") != "unknown":
            raise ValueError("not an Unknown record")
        return cls(d["code"], d["reason"], d.get("chain", []))

    def require(self, min_confidence: int = FLOOR) -> Any:
        _check_threshold(min_confidence)
        raise LowConfidenceError(
            f"no answer to act on: {self.code}: {self.reason}",
            code=self.code, reason=self.reason,
            confidence=0, threshold=min_confidence)

    # Every operation on an Unknown is poisoning, so the operator methods
    # all route through the same function as C's operators.
    def __add__(self, other):       return _poison("add", [self, _coerce(other, "add")])
    def __radd__(self, other):      return _poison("add", [_coerce(other, "add"), self])
    def __sub__(self, other):       return _poison("sub", [self, _coerce(other, "sub")])
    def __rsub__(self, other):      return _poison("sub", [_coerce(other, "sub"), self])
    def __mul__(self, other):       return _poison("mul", [self, _coerce(other, "mul")])
    def __rmul__(self, other):      return _poison("mul", [_coerce(other, "mul"), self])
    def __truediv__(self, other):   return _poison("div", [self, _coerce(other, "div")])
    def __rtruediv__(self, other):  return _poison("div", [_coerce(other, "div"), self])
    def __pow__(self, other):       return _poison("pow", [self, _coerce(other, "pow")])
    def __rpow__(self, other):      return _poison("pow", [_coerce(other, "pow"), self])
    def __neg__(self):              return _poison("neg", [self])
    def lt(self, other):            return _poison("lt", [self, _coerce(other, "lt")])
    def gt(self, other):            return _poison("gt", [self, _coerce(other, "gt")])
    def le(self, other):            return _poison("le", [self, _coerce(other, "le")])
    def ge(self, other):            return _poison("ge", [self, _coerce(other, "ge")])
    def eq(self, other):            return _poison("eq", [self, _coerce(other, "eq")])
    def ne(self, other):            return _poison("ne", [self, _coerce(other, "ne")])


# ═══════════════════════════════════════════════
# C — a value with a trust score
# ═══════════════════════════════════════════════

class C:
    """A value with a trust score from 0 to 256.

    >>> C(42)                      # a literal you wrote: certain
    C(42, confidence=256)
    >>> C(42, confidence=120)      # something you read from outside
    C(42, confidence=120)
    >>> C(None)                    # null is not a value
    Traceback (most recent call last):
    ...
    TypeError: null is not a value. For an answer that does not exist, return Unknown(code, reason)
    """

    __slots__ = ("value", "confidence", "source", "at", "_op", "_inputs")

    is_unknown = False

    def __init__(self, value: Any, confidence: int = CERTAIN, *,
                 source: str = LITERAL_SOURCE, at: str = NOT_RECORDED):
        if value is None:
            raise TypeError(_NULL_MESSAGE)
        if isinstance(value, C):
            raise TypeError(
                "C(C(...)) would replace the inner value's confidence and "
                "provenance. Use the C itself, or restate it explicitly "
                "with C(x.value, x.confidence, source=..., at=...)")
        if isinstance(value, Unknown):
            raise TypeError(
                "C(Unknown(...)) would hide the Unknown so it no longer "
                "poisons what is built from it. Use the Unknown itself: it "
                "already works in every operation, aggregate and to_result()")
        if _too_large(value):
            raise ValueError(f"an int over {MAX_INT_BITS} bits is too large to carry; "
                             "return Unknown(OUT_OF_RANGE, reason) instead")
        if isinstance(value, Decimal) and not value.is_finite():
            raise ValueError("NaN and infinity are not values; "
                             "return Unknown(OUT_OF_RANGE, reason) instead")
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("NaN and infinity are not values; "
                             "return Unknown(OUT_OF_RANGE, reason) instead")
        if isinstance(value, complex) and not cmath.isfinite(value):
            raise ValueError("NaN and infinity are not values; "
                             "return Unknown(OUT_OF_RANGE, reason) instead")
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            raise TypeError("confidence must be a number from 0 to 256")
        if isinstance(confidence, float) and not math.isfinite(confidence):
            raise ValueError("confidence must be a finite number from 0 to 256")
        for name, text in (("source", source), ("at", at)):
            if not isinstance(text, str) or not text.strip():
                raise TypeError(f"{name} must be a non-empty string")
        self._set(value, max(0, min(CERTAIN, int(confidence))), source, at, "input", ())

    def _set(self, value: Any, confidence: int, source: str, at: str,
             op: str, inputs: Tuple[Any, ...]) -> None:
        # The only place a C's fields are written. Everything after
        # construction is read-only (see __setattr__).
        object.__setattr__(self, "value", value)
        object.__setattr__(self, "confidence", confidence)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "at", at)
        object.__setattr__(self, "_op", op)
        object.__setattr__(self, "_inputs", inputs)

    def __setattr__(self, name, value):
        raise AttributeError("a C cannot be changed after it is built; "
                             "compute a new value instead")

    def __delattr__(self, name):
        raise AttributeError("a C cannot be changed after it is built")

    def __reduce__(self):
        return (_rebuild_c, (self.value, self.confidence, self.source, self.at,
                             self._op, self._inputs))

    @classmethod
    def _derived(cls, value: Any, confidence: int, op: str,
                 inputs: Sequence[Any]) -> "C":
        c = cls.__new__(cls)
        # A literal written in code (C(2), or a raw 2 lifted by an operator)
        # has no time of its own, so it neither sets nor erases a stamp: a+1
        # keeps a's stamp. Every other input must be stamped for the result
        # to be; the result's stamp is the latest of them.
        timed = [i for i in inputs
                 if not (isinstance(i, C) and i._op == "input"
                         and i.source == LITERAL_SOURCE and i.at == NOT_RECORDED)]
        stamped = all(isinstance(i, C) and i.at != NOT_RECORDED for i in timed)
        at = max(i.at for i in timed) if stamped and timed else NOT_RECORDED
        c._set(value, max(0, min(CERTAIN, int(confidence))), f"derived by {op}",
               at, op, tuple(inputs))
        return c

    def __repr__(self) -> str:
        return f"C({_show(self.value, 0)}, confidence={self.confidence})"

    def __bool__(self) -> bool:
        return bool(self.value)

    # Ordinary `==`/hash compare the VALUE only, the way anyone reading
    # `computed == C(5)` in a test would expect. Confidence-tracked
    # comparison is the explicit .eq() method, and the two stay different.
    def __eq__(self, other) -> bool:
        if isinstance(other, C):
            return self.value == other.value
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.value)

    # ── arithmetic: value combines normally, confidence is min() ──
    def __add__(self, other):       return _lift("add", [self, _coerce(other, "add")], lambda v: v[0] + v[1])
    def __radd__(self, other):      return _lift("add", [_coerce(other, "add"), self], lambda v: v[0] + v[1])
    def __sub__(self, other):       return _lift("sub", [self, _coerce(other, "sub")], lambda v: v[0] - v[1])
    def __rsub__(self, other):      return _lift("sub", [_coerce(other, "sub"), self], lambda v: v[0] - v[1])
    def __mul__(self, other):       return _lift("mul", [self, _coerce(other, "mul")], lambda v: v[0] * v[1])
    def __rmul__(self, other):      return _lift("mul", [_coerce(other, "mul"), self], lambda v: v[0] * v[1])
    def __truediv__(self, other):   return _lift("div", [self, _coerce(other, "div")], lambda v: v[0] / v[1])
    def __rtruediv__(self, other):  return _lift("div", [_coerce(other, "div"), self], lambda v: v[0] / v[1])
    def __pow__(self, other):       return _lift("pow", [self, _coerce(other, "pow")], lambda v: v[0] ** v[1])
    def __rpow__(self, other):      return _lift("pow", [_coerce(other, "pow"), self], lambda v: v[0] ** v[1])
    def __neg__(self):              return _lift("neg", [self], lambda v: -v[0])

    # ── comparisons: also confidence-tracked, return a C(bool) ──
    def lt(self, other):  return _lift("lt", [self, _coerce(other, "lt")], lambda v: v[0] <  v[1])
    def gt(self, other):  return _lift("gt", [self, _coerce(other, "gt")], lambda v: v[0] >  v[1])
    def le(self, other):  return _lift("le", [self, _coerce(other, "le")], lambda v: v[0] <= v[1])
    def ge(self, other):  return _lift("ge", [self, _coerce(other, "ge")], lambda v: v[0] >= v[1])
    def eq(self, other):  return _lift("eq", [self, _coerce(other, "eq")], lambda v: v[0] == v[1])
    def ne(self, other):  return _lift("ne", [self, _coerce(other, "ne")], lambda v: v[0] != v[1])

    def require(self, min_confidence: int = FLOOR) -> Any:
        """Return the value if its confidence is at least ``min_confidence``.

        Below the threshold it raises LowConfidenceError. The value can still
        be displayed (``result.to_result``), just not used for an action.
        """
        _check_threshold(min_confidence)
        if self.confidence < min_confidence:
            reason = f"confidence {self.confidence} is below the required {min_confidence}"
            raise LowConfidenceError(reason, code=BELOW_THRESHOLD, reason=reason,
                                     confidence=self.confidence, threshold=min_confidence)
        return self.value


def _too_large(v: Any) -> bool:
    """True for an int, or a Fraction part, past MAX_INT_BITS."""
    if isinstance(v, int):
        return v.bit_length() > MAX_INT_BITS
    if isinstance(v, Fraction):
        return max(v.numerator.bit_length(), v.denominator.bit_length()) > MAX_INT_BITS
    return False


_SHOW_MAX = 120   # characters of a value quoted in a reason


def _show(v: Any, limit: int = _SHOW_MAX) -> str:
    """repr() that never fails. For a reason (the default) it also shortens a
    very long value (a 4,000-digit int, a long string); limit=0 keeps it whole."""
    try:
        text = repr(v)
    except ValueError:  # e.g. Python's int-to-text digit limit
        return f"<{type(v).__name__} too long to print>"
    if limit and len(text) > limit:
        return f"{text[:limit - 20]}... ({len(text)} characters)"
    return text


def _would_be_too_large(op: str, values: Sequence[Any]) -> bool:
    """Refuse, before computing, the two operations whose cost grows with the
    result: an exact power with a huge exponent, and a huge repeat."""
    if op == "pow" and len(values) == 2:
        base, exp = values
        # Fraction(n, 1) as an exponent is computed exactly, like the int n.
        if isinstance(exp, Fraction) and exp.denominator == 1:
            exp = exp.numerator
        if isinstance(exp, int) and isinstance(base, (int, Fraction)):
            if isinstance(base, Fraction):
                bits = max(base.numerator.bit_length(), base.denominator.bit_length())
                exp = abs(exp)
            else:
                bits = abs(base).bit_length()
            # |base| >= 2**(bits-1), so the result has at least exp*(bits-1) bits.
            return exp > 0 and bits > 1 and exp * (bits - 1) > MAX_INT_BITS
    if op == "mul" and len(values) == 2:
        for seq, n in (values, values[::-1]):
            if isinstance(seq, (str, bytes, list, tuple)) and isinstance(n, int):
                return len(seq) * n > MAX_REPEAT_LEN
    return False


def _sum_exact_order(values: Sequence[Any]) -> Any:
    """A sum that is the same on every Python version.

    Python 3.12 changed sum() of floats to compensated summation, so the same
    floats could sum differently on 3.11 and 3.12 and break audit replay.
    Floats use math.fsum (correctly rounded, the same everywhere), ints stay
    exact, and anything else is added strictly left to right.
    """
    if all(isinstance(v, (int, float)) for v in values):
        if any(isinstance(v, float) for v in values):
            return math.fsum(values)
        return sum(values)
    # Start from 0 so a sum is numeric: "a" + "b" is not a sum.
    return reduce(lambda a, b: a + b, values, 0)


def _rebuild_c(value, confidence, source, at, op, inputs) -> C:
    """Unpickle a C exactly as it was, operation and inputs included."""
    c = C.__new__(C)
    c._set(value, confidence, source, at, op, tuple(inputs))
    return c


# ═══════════════════════════════════════════════
# The shared rules: coerce, lift, poison
# ═══════════════════════════════════════════════

def _coerce(x: Any, op: str) -> Union[C, Unknown]:
    if isinstance(x, (C, Unknown)):
        return x
    if x is None:
        raise TypeError(_NULL_MESSAGE)
    if isinstance(x, (int, float, bool, str)):
        return C(x)
    raise TypeError(
        f"can't use {x!r} ({type(x).__name__}) in a confidence expression "
        f"({op}); wrap it in C(...) first")


def _poison(op: str, operands: Sequence[Union[C, Unknown]]) -> Unknown:
    unknowns: List[Unknown] = []
    for x in operands:
        # The same Unknown object twice (u * u) is one origin, not two: adding
        # its chain again would double the chain on every self-combination.
        if isinstance(x, Unknown) and not any(x is u for u in unknowns):
            unknowns.append(x)
    first = unknowns[0]
    chain: List[str] = list(first.chain)
    chain.append(f"{op}: poisoned by {first.code}")
    for other in unknowns[1:]:
        chain.append(f"{op}: also {other.code}: {other.reason}")
        chain.extend(other.chain)
    return Unknown(first.code, first.reason, chain=chain)


def _lift(op: str, operands: Sequence[Union[C, Unknown]],
          compute: Callable[[List[Any]], Any]) -> Union[C, Unknown]:
    if any(isinstance(x, Unknown) for x in operands):
        return _poison(op, operands)
    values = [x.value for x in operands]
    if _would_be_too_large(op, values):
        return Unknown(OUT_OF_RANGE, f"{op}: the result would be too large to represent")
    try:
        v = compute(values)
    except ZeroDivisionError:
        return Unknown(OUT_OF_RANGE, f"{op}: division by zero")
    except (OverflowError, MemoryError):
        return Unknown(OUT_OF_RANGE, f"{op}: the result is too large to represent")
    except ArithmeticError as exc:   # e.g. decimal.InvalidOperation
        return Unknown(OUT_OF_RANGE, f"{op}: no defined result ({type(exc).__name__})")
    except TypeError as exc:
        return Unknown(MALFORMED, f"{op}: these values cannot be combined ({exc})")
    if _too_large(v):
        return Unknown(OUT_OF_RANGE, f"{op}: the result is too large to represent")
    if isinstance(v, Decimal) and not v.is_finite():
        return Unknown(OUT_OF_RANGE, f"{op}: the result is not a finite number")
    if isinstance(v, float) and not math.isfinite(v):
        return Unknown(OUT_OF_RANGE, f"{op}: the result is not a finite number")
    if isinstance(v, complex):
        if not any(isinstance(x.value, complex) for x in operands):
            # e.g. C(-1) ** 0.5: real inputs, no real answer.
            return Unknown(OUT_OF_RANGE, f"{op}: the result is not a real number")
        if not cmath.isfinite(v):
            return Unknown(OUT_OF_RANGE, f"{op}: the result is not a finite number")
    conf = min(x.confidence for x in operands)
    return C._derived(v, conf, op, operands)


# ═══════════════════════════════════════════════
# Aggregates — same rule as everywhere else: confidence is the min
# across every element, and one Unknown poisons the whole aggregate.
# ═══════════════════════════════════════════════

def csum(items: Iterable[Union[C, Unknown, int, float]]) -> Union[C, Unknown]:
    """Sum. One Unknown anywhere makes the total Unknown, with every
    Unknown's reason kept in the chain. The empty sum is 0.

    The total is one "sum" step over every item, so it is the same on every
    Python version: floats are added with ``math.fsum`` (correctly rounded),
    ints stay exact, and anything else is added left to right from 0.
    """
    values = [_coerce(x, "sum") for x in items]
    if not values:
        return C(0)
    return _lift("sum", values, _sum_exact_order)


def cmean(items: Iterable[Union[C, Unknown, int, float]]) -> Union[C, Unknown]:
    values = [_coerce(x, "mean") for x in items]
    if not values:
        return Unknown(MISSING_INPUT, "the mean of no values is not defined")
    total = csum(values)
    if isinstance(total, Unknown):
        return _poison("mean", [total])
    return _lift("mean", [total, C(len(values))], lambda v: v[0] / v[1])


def cmin_conf(items: Iterable[Union[C, Unknown]]) -> int:
    """The confidence of the least trustworthy item. An Unknown counts as 0."""
    confs = [x.confidence for x in items]
    return min(confs) if confs else 0


def agree(a: Union[C, Unknown], b: Union[C, Unknown]) -> Union[C, Unknown]:
    """Two readings of the same thing. Equal values agree, and the result's
    confidence is the lower of the two. Different values are an Unknown
    (CONFLICTING_SOURCES): nothing here settles which one is right."""
    a, b = _coerce(a, "agree"), _coerce(b, "agree")
    if isinstance(a, Unknown) or isinstance(b, Unknown):
        return _poison("agree", [a, b])
    if a.value != b.value:
        return Unknown(CONFLICTING_SOURCES, f"{_show(a.value)} and {_show(b.value)} disagree")
    return C._derived(a.value, min(a.confidence, b.confidence), "agree", [a, b])


def corroborate(a: Union[C, Unknown], b: Union[C, Unknown]) -> Union[C, Unknown]:
    """Two independent sources reporting the same value.

    This is the one place confidence can rise, and only by a fixed rule:

    * different values: Unknown (CONFLICTING_SOURCES), nothing settles it;
    * either source below INTAKE: the lower confidence, no lift (a weak
      source does not become strong by agreeing with another weak one);
    * otherwise: at least AGREE (180), never above CERTAIN. A value both
      sources hold at CERTAIN stays CERTAIN.

    Every other operation in this library can only lower confidence. This
    exception is recorded in the provenance as op "corroborate".

    The two must be independent. The same object twice, or two inputs read
    from the same named source, is one source: no lift.
    """
    a, b = _coerce(a, "corroborate"), _coerce(b, "corroborate")
    if isinstance(a, Unknown) or isinstance(b, Unknown):
        return _poison("corroborate", [a, b])
    if a.value != b.value:
        return Unknown(CONFLICTING_SOURCES, f"{_show(a.value)} and {_show(b.value)} disagree")
    low = min(a.confidence, b.confidence)
    same_source = a is b or (a._op == b._op == "input" and a.source == b.source
                             and a.source != LITERAL_SOURCE)
    if low < INTAKE or same_source:
        conf = low
    else:
        conf = min(CERTAIN, max(AGREE, low))
    return C._derived(a.value, conf, "corroborate", [a, b])


def sigmoid(x: Union[C, Unknown, int, float]) -> Union[C, Unknown]:
    """The logistic activation, confidence-tracked. Bounded to [0, 1]: for
    |x| past about 37 the float result rounds to exactly 1.0 (or, past about
    745, exactly 0.0)."""
    c = _coerce(x, "sigmoid")
    if isinstance(c, Unknown):
        return _poison("sigmoid", [c])
    try:
        v = 1.0 / (1.0 + math.exp(-c.value))
    except OverflowError:
        v = 0.0 if c.value < 0 else 1.0
    except TypeError as exc:
        return Unknown(MALFORMED, f"sigmoid: {exc}")
    return C._derived(v, c.confidence, "sigmoid", [c])


def mse(predicted: Iterable[Union[C, Unknown, int, float]],
        actual: Iterable[Union[C, Unknown, int, float]]) -> Union[C, Unknown]:
    """Mean squared error, confidence-tracked. If one label was never
    recorded, the result is Unknown: a model can't honestly claim to have
    learned from data it didn't have.

    >>> mse([C(0.9), C(0.2), C(0.6)], [C(1), C(0), C(1)])
    C(0.07, confidence=256)
    >>> mse([C(0.9), C(0.2), C(0.6)], [C(1), C(0), Unknown(MISSING_INPUT, "label 3 not recorded")])
    UNKNOWN(MISSING_INPUT: label 3 not recorded)
    """
    p = [_coerce(x, "mse") for x in predicted]
    a = [_coerce(x, "mse") for x in actual]
    if not p and not a:
        return Unknown(MISSING_INPUT, "mse of no points is not defined")
    if len(p) != len(a):
        return Unknown(MALFORMED,
                       f"predicted and actual differ in length ({len(p)} vs {len(a)})")
    unknowns = [x for x in p + a if isinstance(x, Unknown)]
    if unknowns:
        return _poison("mse", unknowns)
    try:
        sq = [(pi.value - ai.value) ** 2 for pi, ai in zip(p, a)]
    except (OverflowError, MemoryError):
        return Unknown(OUT_OF_RANGE, "mse: a squared error is too large to represent")
    except ArithmeticError as exc:
        return Unknown(OUT_OF_RANGE, f"mse: no defined result ({type(exc).__name__})")
    except TypeError as exc:
        return Unknown(MALFORMED, f"mse: these values cannot be combined ({exc})")
    try:
        mean = _sum_exact_order(sq) / len(sq)
    except OverflowError:
        return Unknown(OUT_OF_RANGE, "mse: the mean is too large to represent")
    except ArithmeticError as exc:
        return Unknown(OUT_OF_RANGE, f"mse: no defined result ({type(exc).__name__})")
    except TypeError as exc:
        return Unknown(MALFORMED, f"mse: these values cannot be combined ({exc})")
    if ((isinstance(mean, float) and not math.isfinite(mean))
            or (isinstance(mean, complex) and not cmath.isfinite(mean))
            or (isinstance(mean, Decimal) and not mean.is_finite())):
        return Unknown(OUT_OF_RANGE, "mse: the result is not a finite number")
    if _too_large(mean):
        return Unknown(OUT_OF_RANGE, "mse: the result is too large to represent")
    return C._derived(mean, cmin_conf(p + a), "mse", p + a)


__all__ = [
    "C", "Unknown", "LowConfidenceError", "REASONS",
    "csum", "cmean", "cmin_conf", "agree", "corroborate", "sigmoid", "mse",
    "CERTAIN", "INTAKE", "AGREE", "FLOOR",
    "MISSING_INPUT", "CONFLICTING_SOURCES", "BELOW_THRESHOLD", "TIMEOUT",
    "OUT_OF_RANGE", "UNVERIFIED_SOURCE", "MALFORMED",
    "NOT_RECORDED", "LITERAL_SOURCE", "MAX_INT_BITS", "MAX_REPEAT_LEN",
    "__version__",
]
