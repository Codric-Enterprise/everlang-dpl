# everconf

A value that carries how much you can trust it. Zero dependencies.

```python
from everconf import C, Unknown, MISSING_INPUT

total = C(88) + C(76) + Unknown(MISSING_INPUT, "label 3 was never recorded") + C(91)
# UNKNOWN(MISSING_INPUT: label 3 was never recorded) — not 255 with the gap skipped
```

Two kinds of result, and nothing else:

- `C(value, confidence)`: a real value with a trust score from 0 to 256.
- `Unknown(code, reason)`: no answer exists. Confidence is always 0, and it has a reason code from the registry and a human-readable reason.

Null, `None`, and `NaN` are never returned. `C(None)` raises. An Unknown poisons every computation built from it, and keeps the origin's code and reason.

## Version 0.2.1

A bug-fix release from two reviews. Results that change: float sums are now correctly rounded (`math.fsum`), a sum is one `sum` step in the provenance, and a few inputs that used to slip through now raise or give an Unknown. See [CHANGELOG.md](CHANGELOG.md).

## Version 0.2.0: breaking changes from 0.1.0

- `UNKNOWN` (a singleton with no reason) is gone. Use `Unknown(code, reason)`.
- `unwrap(default=None)` is gone. It returned a null. Use `.require(min_confidence)`, or read `.value` on a `C` you already checked.
- `C(None)` raises `TypeError`.
- `require(floor=...)` is now `require(min_confidence=...)`.

## Confidence

```python
from everconf import C, INTAKE

measured = C(10, confidence=256)      # you measured this yourself
from_api = C(20, confidence=INTAKE)   # 120: read from outside
(measured + from_api).confidence      # 120 — no more certain than its weakest input
```

Confidence only falls through a calculation, with one exception: `corroborate(a, b)`. When two independent sources of at least 120 agree, the result is at least 180. The exception is recorded in the provenance as `corroborate`.

## Gates

```python
value.require(min_confidence=128)   # raises LowConfidenceError below 128
```

Below the threshold a value can still be displayed (`everconf.result.to_result`), but it must not drive an action.

## Semantics worth knowing

- **A comparison does not gate.** `x.gt(y)` returns a `C(bool)` that carries confidence, but `if x.gt(y):` reads only the bool. Call `.require()` on it first when the answer drives an action.
- **Which Unknown wins.** When several Unknowns meet, the leftmost one is the origin: its code and reason are kept, and the others are listed in the chain. So `a + b` and `b + a` can report different codes.
- **`==` compares values only.** `C(5, 10) == C(5, 256)` is True, so a set or dict key keeps only one of them. `C(5) == 5` is False. Use `.eq()` for a confidence-tracked comparison.
- **Agreement uses Python equality.** `agree` and `corroborate` treat `1`, `1.0` and `True` as equal, and `0.1 + 0.2` as different from `0.3`. The result takes the first value's type.
- **Empty aggregates.** `csum([])` is `C(0)`, `cmean([])` and `mse([], [])` are `Unknown(MISSING_INPUT)`, and `cmin_conf([])` is 0.
- **Confidence 0 is not Unknown.** Both show score 0 and "can't tell", but `C(x, 0).require(0)` returns `x`, while an Unknown never passes `require`. Percent is rounded: 255 shows 100 and 1 shows 0.
- **Timestamps.** A derived value's `at` is the latest stamp of its inputs (by string order, so use one format, such as ISO 8601 UTC). A literal written in code has no stamp and does not erase one. Any other unstamped input makes the result "not recorded".
- **Confidence out of range.** A confidence below 0 or above 256 is clamped, and a fraction is truncated. NaN or infinity raises `ValueError`.
- **Sums are the same on every Python.** `csum`, `cmean` and `mse` add floats with `math.fsum`, so an audit log written on one Python version replays exactly on another.
- **Size bounds.** An int over `MAX_INT_BITS` (14,000 bits, about 4,200 digits) is refused at construction. A power or repeat that would build something larger, or a string or list over `MAX_REPEAT_LEN` items, returns `Unknown(OUT_OF_RANGE)` without computing it.
- **No wrapping.** `C(C(...))` and `C(Unknown(...))` raise `TypeError`: wrapping would reset a confidence or hide an Unknown.

## The app result shape

`everconf.result.to_result` and the adapter return one JSON shape: `value`, `state`, `score`, `percent`, `label`, `reasons`, `chain`, `evidence`, `provenance`. See [docs/JSON.md](docs/JSON.md) for the field list and worked examples.

## Reads from a model

`everconf.reads.wrap_read(kind, document, answer)` scores a model's clause, tone, or motive read. Each quote must appear verbatim in the document, or it is Unknown. Each read lists the words that drove its score. Local rules that the model did not report are surfaced as Unknown, not dropped.

## Financial profile

`everconf.profile`: a strict profile that halts any action on an unknown, an append-only hash-chained audit log, and deterministic replay. See [docs/FINANCIAL_CONTINUITY.md](docs/FINANCIAL_CONTINUITY.md) for the plain-English spec.

## Adapter for the Express server

```bash
python3 -m everconf.adapter --port 8787        # loopback only
```

`adapters/express/everconf-wrap.mjs` is a zero-dependency Node client. A timeout, an unreachable service, or a bad reply comes back as an Unknown in the same shape.

## Tests

Standard library only. From this folder (the one that holds `pyproject.toml`):

```bash
python3 -m unittest discover -s tests          # or: python3 -m pytest
node --test adapters/express/wrap.test.mjs     # the Express adapter client
```

One regression test needs the Ever interpreter from the monorepo and is skipped when it is not present.

## Install

```bash
pip install everconf
```

Python 3.9 or newer. No runtime dependencies. To build it yourself: `python3 -m build`, then `pip install dist/everconf-*.whl`.

## Changes

See [CHANGELOG.md](CHANGELOG.md).

## What this is not

Not a statistics library. No distributions, no standard deviations, no Bayesian updates. It is one int anyone can read at a glance, because most pipelines don't need a posterior. They need to stop lying when something is missing.

Licensed MIT. Confidence-value core of Ever.
