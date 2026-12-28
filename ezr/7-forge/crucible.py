#!/usr/bin/env python3
"""
crucible.py — the four lanes, piped into one vessel that burns errors out.

merge.py lets each lane run end to end on its own and only compares what
comes out. That keeps the lanes honest, but it lets an error travel: a
lexer that misreads one token hands its whole lane a wrong program, and
by the time the lanes meet, one broken part has become a dissenting
result. Two broken parts in two different lanes become a 2-2 split, and
the merge has to withhold an answer that three good parts at every
stage could have given.

The crucible pipes the lanes together at every joint instead. Each
stage melts down all four parts, votes, and pours only the pure metal
into the next stage:

    tokens   all four lexers read the text; the majority's tokens are
             the pure tokens, and every lexer that read otherwise is
             burned out as slag
    tree     all four parsers read the PURE tokens -- not their own
             lane's -- so a bad lexer upstream can no longer drag a good
             parser down with it; dissenting parsers are slag
    call     the entry point goes through the same two pours
    result   all four executors run the PURE tree; dissenting executors
             are slag

An impurity is removed at the stage where it formed and never reaches
the next one. That is the whole difference from merge.py, and it is why
the crucible can answer where the merge has to withhold: a broken lexer
in one lane and a broken executor in another still leave three of four
parts agreeing at every pour.

What the crucible does not do is make up purity it did not find.

    every pour 4 of 4   the value keeps its own confidence
    weakest pour 3 of 4 the value is scaled by 3/4, and every burned
                        part is named with the stage it failed at
    any pour 2 of 4     withheld: Z, and the pour where the melt split.
    or less             Re-piping cannot help when the parts at one
                        stage do not agree on what is pure.

The bar at each pour is VOWELS.md's oracle, unchanged (merge.QUORUM):
at least three parts agreeing, and two-thirds of those that answered.
A burned part is reported even when its error would not have changed
the answer, because the crucible cannot know the error is harmless on
the next program.

P5, the parser emitted from GRAMMAR.ebnf, still reads the pure tokens as
a witness; it is reported, and it never moves the answer.

    python3 crucible.py program.ezr                 run a file
    python3 crucible.py -e "1 + 2 * 3"              run an expression
    python3 crucible.py file.ezr --call "f(4)"      choose the entry point
    python3 crucible.py file.ezr -v                 every pour, every part

Exit status: 0 a value, 1 a refusal or Z, 3 withheld because a pour
split, 2 bad usage -- the same as merge.py.

Codric Enterprise · Ricky (Dreid) · 2026
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Dict, List, Optional, Tuple

from algebra import Config, Outcome, canon, show_line
from contract import LexOut, ParseOut, Prog, Tok
from ever import Defect, E, e_z
from executors import run as execute
from lanes import LANES, WITNESS, Lane, lexers, parsers, verdict
from merge import EXIT_OK, EXIT_REFUSED, EXIT_WITHHELD, Vote, _scaled, cli

# Every part is run total: any exception it raises is its verdict at that
# pour, so catching everything here is the design, not a shortcut.
# pylint: disable=broad-exception-caught


# ═════════════════════════════════════════════
# Slag — the parts burned out
# ═════════════════════════════════════════════


@dataclass
class Slag:
    lane: str
    stage: str  # lexer | parser | executor | where
    part: str
    text: str  # program | call
    detail: str

    def line(self) -> str:
        on = "" if self.text == "program" else f" (on the {self.text})"
        return f"{self.lane}: {self.stage} {self.part}{on} -- {self.detail}"


@dataclass
class Ingot:
    """What came out of the crucible, and everything it burned to get there."""

    src: str
    call: Optional[str]
    pours: List[Vote] = field(default_factory=list)
    slag: List[Slag] = field(default_factory=list)
    answer: str = ""
    value: Optional[E] = None
    shown: List[E] = field(default_factory=list)
    withheld: str = ""
    witness: str = ""
    pure_tree: str = ""

    @property
    def pure(self) -> bool:
        """Nothing burned: every part at every pour agreed."""
        return all(v.unanimous for v in self.pours)

    @property
    def weakest(self) -> Tuple[int, int]:
        """The least agreement any pour that carries the value reached."""
        carrying = [v for v in self.pours if v.stage != "where"] or [Vote("none", {})]
        v = min(carrying, key=lambda p: Fraction(p.agree, max(p.total, 1)))
        return v.agree, v.total

    @property
    def witness_agrees(self) -> bool:
        return not self.witness or self.witness == self.pure_tree

    def exit_code(self) -> int:
        if self.withheld:
            return EXIT_WITHHELD
        if self.value is None:
            return EXIT_OK if self.answer.startswith("NOENTRY") else EXIT_REFUSED
        return EXIT_REFUSED if self.value.is_z else EXIT_OK


def _lane(name: str) -> Lane:
    return next(lane for lane in LANES if lane.name == name)


def _first_split(got: List[Tok], pure: List[Tok]) -> str:
    for i, (x, y) in enumerate(zip(got, pure)):
        if x.canon() != y.canon():
            return f"token {i}: reads {x.canon()} where the pure tokens have {y.canon()}"
    return f"reads {len(got)} tokens where the pure tokens have {len(pure)}"


# ═════════════════════════════════════════════
# The pours
# ═════════════════════════════════════════════


def _pour_tokens(ing: Ingot, text: str, label: str) -> Tuple[Optional[LexOut], str]:
    """All four lexers on the text. Returns (pure tokens, split reason)."""
    prefix = "" if label == "program" else "call "
    lexed: Dict[str, LexOut] = {}
    answers: Dict[str, str] = {}
    for lane in LANES:
        try:
            lo = lexers()[lane.lexer](text)
            lexed[lane.name] = lo
            answers[lane.name] = lo.canon()
        except Exception as exc:
            answers[lane.name] = f"CRASH[lex/{type(exc).__name__}]"
    vote = Vote(prefix + "tokens", answers)
    ing.pours.append(vote)
    if not vote.consensus:
        return None, f"the lexers split {_split(vote)} on what the {label} reads"
    pure = next((lexed[n] for n, a in answers.items() if a == vote.top and n in lexed), None)
    for name in vote.dissenters():
        lane = _lane(name)
        got = lexed.get(name)
        if got is None:
            detail = answers[name]
        elif pure is not None and got.ok and pure.ok:
            detail = _first_split(got.toks, pure.toks)
        else:
            detail = f"reads {answers[name]} where the pure tokens are {vote.top}"
        ing.slag.append(Slag(name, "lexer", lane.lexer, label, detail))
    if pure is None:
        ing.answer = vote.top  # three or more lexers crashed the same way
    return pure, ""


def _pour_tree(ing: Ingot, pure_lo: LexOut, label: str) -> Tuple[Optional[ParseOut], str]:
    """All four parsers on the PURE tokens. Returns (pure tree, split reason)."""
    prefix = "" if label == "program" else "call "
    parsed: Dict[str, ParseOut] = {}
    answers: Dict[str, str] = {}
    for lane in LANES:
        try:
            po = parsers()[lane.parser](pure_lo.toks)
            parsed[lane.name] = po
            answers[lane.name] = verdict(pure_lo, po)
        except Exception as exc:
            answers[lane.name] = f"CRASH[parse/{type(exc).__name__}]"
    vote = Vote(prefix + "tree", answers)
    ing.pours.append(vote)
    if not vote.consensus:
        return None, f"the parsers split {_split(vote)} on what the {label} says"
    for name in vote.dissenters():
        lane = _lane(name)
        detail = f"given the pure tokens it builds {answers[name]}; the pure tree is {vote.top}"
        ing.slag.append(Slag(name, "parser", lane.parser, label, detail))
    pure = next((parsed[n] for n, a in answers.items() if a == vote.top and n in parsed), None)
    if pure is None:
        ing.answer = vote.top
        return None, ""
    if pure.fail is not None:
        # Refusals: the parsers that agree on the refusal should also agree
        # on where it is. A split there is reported, never an answer.
        where = {
            n: str(po.fail.pos)
            for n, po in parsed.items()
            if answers[n] == vote.top and po.fail is not None
        }
        wvote = Vote(prefix + "where", where)
        ing.pours.append(wvote)
        for name in wvote.dissenters():
            ing.slag.append(
                Slag(
                    name,
                    "where",
                    _lane(name).parser,
                    label,
                    f"refuses at {where[name]}; {wvote.agree} parsers refuse at {wvote.top}",
                )
            )
    return pure, ""


def _pour_front(ing: Ingot, text: str, label: str) -> Tuple[Optional[ParseOut], str, str]:
    """Tokens then tree. Returns (pure tree, refusal, split reason)."""
    pure_lo, split = _pour_tokens(ing, text, label)
    if split:
        return None, "", split
    if pure_lo is None:
        return None, ing.answer, ""
    if label == "program":
        ing.pure_tree = verdict(pure_lo, None) if not pure_lo.ok else ""
    if not pure_lo.ok:
        return None, verdict(pure_lo, None), ""
    pure_po, split = _pour_tree(ing, pure_lo, label)
    if split:
        return None, "", split
    if label == "program":
        ing.pure_tree = verdict(pure_lo, pure_po)
        _witness(ing, pure_lo)
    if pure_po is None:
        return None, ing.answer, ""
    if not pure_po.ok:
        return None, verdict(pure_lo, pure_po), ""
    return pure_po, "", ""


def _witness(ing: Ingot, pure_lo: LexOut) -> None:
    try:
        ing.witness = verdict(pure_lo, parsers()[WITNESS](pure_lo.toks))
    except Exception as exc:
        ing.witness = f"CRASH[parse/{type(exc).__name__}]"


def _refined(value: E, agree: int, total: int, burned: int) -> E:
    """The value, trusted no further than its weakest pour."""
    out = _scaled(value, agree, total)
    if out is not value and not out.is_z:
        parts = "part" if burned == 1 else "parts"
        out.reason = f"{burned} {parts} burned out; weakest pour {agree} of {total}"
    return out


# ═════════════════════════════════════════════
# The melt
# ═════════════════════════════════════════════


def smelt(src: str, call: Optional[str] = None, cfg: Optional[Config] = None) -> Ingot:
    """Pipe all four lanes through every pour and return what is left."""
    ing = Ingot(src, call)
    tree, refusal, split = _pour_front(ing, src, "program")
    if split:
        return _withhold(ing, split)
    if tree is None:
        ing.answer = refusal
        return ing

    entry: Optional[Prog] = None
    if call is not None:
        ctree, refusal, split = _pour_front(ing, call, "call")
        if split:
            return _withhold(ing, split)
        if ctree is None:
            ing.answer = f"REFUSED[call/{refusal}]"
            return ing
        entry = ctree.ast if isinstance(ctree.ast, Prog) else None
        if entry is None or entry.defs or entry.expr is None:
            ing.answer = "REFUSED[call/not an expression]"
            return ing

    outs: Dict[str, Outcome] = {}
    answers: Dict[str, str] = {}
    for lane in LANES:
        try:
            out = execute(lane.executor, tree.ast, entry, cfg)
            outs[lane.name] = out
            answers[lane.name] = out.canon()
        except Exception as exc:
            answers[lane.name] = f"CRASH[execute/{type(exc).__name__}]"
    vote = Vote("result", answers)
    ing.pours.append(vote)
    if not vote.consensus:
        return _withhold(ing, f"the executors split {_split(vote)} on what the program means")
    for name in vote.dissenters():
        lane = _lane(name)
        detail = f"given the pure tree it computes {answers[name]}; the pure result is {vote.top}"
        ing.slag.append(Slag(name, "executor", lane.executor, "program", detail))

    ing.answer = vote.top
    outcome = next((outs[n] for n, a in answers.items() if a == vote.top and n in outs), None)
    if outcome is not None:
        ing.shown = list(outcome.shown)
        if outcome.value is not None:
            agree, total = ing.weakest
            burned = sum(1 for s in ing.slag if s.stage != "where")
            ing.value = _refined(outcome.value, agree, total, burned)
            ing.answer = Outcome(value=ing.value, shown=ing.shown).canon()
    return ing


def _withhold(ing: Ingot, why: str) -> Ingot:
    ing.withheld = why
    ing.value = e_z("crucible", why, Defect.UNBOUND)
    ing.answer = canon(ing.value)
    return ing


def _split(v: Vote) -> str:
    return "-".join(str(len(lanes)) for lanes in v.groups.values())


# ═════════════════════════════════════════════
# Reporting
# ═════════════════════════════════════════════


def report(ing: Ingot, verbose: bool = False) -> str:
    out: List[str] = []
    for v in ing.pours:
        if verbose or not v.unanimous or v.stage in ("tokens", "tree", "result"):
            out.append("  " + v.line())
        if verbose:
            for lane, answer in v.answers.items():
                out.append(f"      {lane}  {answer}")
    if ing.witness and not ing.witness_agrees:
        out.append(f"  grammar witness {WITNESS} disagrees: {ing.witness}")
    for s in ing.slag:
        out.append("  burned " + s.line())
    for s in ing.shown:
        out.append("  show   " + show_line(s))
    if ing.withheld:
        out.append(f"  answer withheld: {ing.withheld}")
    elif ing.value is not None:
        agree, total = ing.weakest
        tail = "" if agree == total else f"  (weakest pour {agree} of {total})"
        out.append(f"  answer {show_line(ing.value)}{tail}")
    else:
        out.append(f"  answer {ing.answer}")
    return "\n".join(out)


def _run(text: str, call: Optional[str], cfg: Config, verbose: bool) -> Tuple[str, int]:
    ing = smelt(text, call, cfg)
    return report(ing, verbose), ing.exit_code()


def main(argv: Optional[List[str]] = None) -> int:
    return cli(argv, "crucible", "Pipe a program through all four lanes, burning errors out.", _run)


__all__ = ["Slag", "Ingot", "smelt", "report"]

if __name__ == "__main__":
    sys.exit(main())
