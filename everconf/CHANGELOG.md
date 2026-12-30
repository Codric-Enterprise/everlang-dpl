# Changelog

All notable changes to everconf are recorded here. Versions follow
[Semantic Versioning](https://semver.org/).

## 0.2.1

Bug fixes from two reviews of 0.2.0: a theoretical review of the confidence
algebra (ids M, S, N) and an experimental review (ids A). Requires Python 3.9
or newer (`requires-python = ">=3.9"`); tested on 3.9 through 3.14. Still no
runtime dependencies.

### Results that change

- **A1** `csum`, `cmean` and `mse` give the same float on every Python. Python
  3.12 changed `sum()` of floats, so `mse` differed between 3.11 and 3.12 and an
  audit log failed `replay` across versions. Floats are now added with
  `math.fsum` (correctly rounded), ints stay exact, and anything else is added
  left to right from 0. Float sums may differ in the last digit from 0.2.0, so a
  0.2.0 log with float `csum`, `cmean` or `mse` decisions can report `result`
  mismatches on replay.
- A sum is one `sum` step in the provenance (no `C(0)` seed, no step per
  term), and a poisoned sum's chain reads `sum: poisoned by ...` instead of
  `add: poisoned by ...`. `csum` of strings is `Unknown(MALFORMED)`.
- **S2** A literal written in code no longer erases a timestamp: `a + 1`,
  `csum` and `cmean` keep the latest stamp of their real inputs.

### Fixed

- **M1** `to_result`, `provenance` and `decide` no longer hit the recursion
  limit on deep derivations (an iterative walk).
- **M2** `corroborate` no longer lifts a value corroborated by itself: the same
  object, or two reads from the same named source, is one source.
- **M3** `source` and `at` must be non-empty strings, so no null reaches a
  result or the audit log.
- **M4 / A2** A complex result of real inputs (`C(-1) ** 0.5`) is
  `Unknown(OUT_OF_RANGE)`, and non-finite complex values are refused, so
  `(nan+nanj)` and `(inf+infj)` cannot appear.
- **A3** `C(C(...))` and `C(Unknown(...))` raise `TypeError` naming what to use
  instead; wrapping used to reset confidence to 256 or hide the Unknown.
- **A4 / S7** `Decimal('NaN')` and `Decimal('Infinity')` are refused, and a
  decimal error in an operation is `Unknown(OUT_OF_RANGE)`.
- **A5 / N11** A power or repeat whose result would be too large returns
  `Unknown(OUT_OF_RANGE)` before computing it: `C(3) ** C(10**8)`,
  `C(3) ** C(Fraction(10**8))`, `C("a") * C(2**62)`. A `MemoryError` in an
  operation is also an Unknown. New bounds: `MAX_INT_BITS` (14,000 bits) and
  `MAX_REPEAT_LEN` (10,000,000).
- **A6** An int over `MAX_INT_BITS` is refused at construction and an
  operation that would make one is an Unknown, so every value prints and
  serialises under Python's 4,300-digit limit. `repr` cannot fail, and a value
  quoted in a reason is shortened to 120 characters.
- **A7** The adapter answers every bad body with an Unknown-shaped 400
  (`NaN`, `Infinity`, `1e400`, huge ints, bad UTF-8, absurd nesting) instead of
  dropping the connection, and an unexpected error is a 500 envelope.
- **A8** `replay` reports a bad line (not JSON, not an object, unknown profile
  or computation, missing fields) as a mismatch instead of raising.
- **S1** A poisoned `csum` or `cmean` is linear, with one chain step.
- **S3** A NaN or infinite confidence raises one `ValueError`.
- **S4** `C` and `Unknown` are immutable after construction.
- **S5** `agree` and `corroborate` accept plain numbers like the operators do.
- `Unknown(chain="abc")` raises `TypeError` instead of splitting the string.
- `Profile(threshold=...)` takes only an int from 0 to 256 (not a bool or float).
- `decide` refuses inputs that are not JSON-safe, so every decision can be
  logged and replayed.
- The test that needs the Ever monorepo's interpreter is skipped when it is
  absent.

### Documentation

- README: a semantics section (**S6** comparisons do not gate; **N1** the
  leftmost Unknown is the origin; **N2** `==` compares values only; **N3**
  agreement uses Python equality; **N4** empty aggregates; **N9** confidence 0
  vs Unknown, percent rounding; **N10** timestamps; **N8** clamping), and
  **N7** the `sigmoid` docstring says [0, 1].
- The reason-code spec (`spec/reason_codes.tsv`) and its registry test ship in
  the source distribution (**N12**).

### Not changed (deliberately)

- **N8** Confidence outside 0..256 is still clamped, not refused; refusing it
  is a visible change left for 0.3.
- **N5 / N6** A raw NaN operand still raises while a computed one becomes an
  Unknown, and unsupported operators (`//`, `%`, `abs`, `<`) still raise
  `TypeError`. Both fail closed.
- `AuditLog` still leaves its `<log>.lock` file beside the log: removing it
  after each append would race with a concurrent writer.

## 0.2.0

First release as a standalone package, extracted from the Ever monorepo.

### Breaking changes from 0.1.0

- `UNKNOWN` (a singleton with no reason) is gone. Use `Unknown(code, reason)`.
- `unwrap(default=None)` is gone. It returned a null. Use `.require(min_confidence)`, or read `.value` on a `C` you already checked.
- `C(None)` raises `TypeError`.
- `require(floor=...)` is now `require(min_confidence=...)`.

### Packaging

- The version is single-sourced from `everconf.__version__`.
- The source distribution carries the docs, the tests and the Express adapter.
  The Financial Continuity spec is now in `docs/FINANCIAL_CONTINUITY.md`.
- Requires Python 3.9 or newer. Still no runtime dependencies.

## 0.1.0

- Initial version: confidence-tracked values `C`, with the reasonless `UNKNOWN`
  singleton and `unwrap(default=None)`.
