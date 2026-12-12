"""Blind ABX test of the correction: `pararoom abx`.

A = corrected, B = level-matched bypass. In each trial the box is set to A, B or a hidden X
(randomly A or B) as often as the listener likes; then the listener says whether X was A or B.
The bypass is level-matched by the design and, with a phase FIR, delayed by the same latency, so
loudness and timing give nothing away; the switch is the same 21 ms crossfade both ways.

The score is checked against guessing: p = P(at least this many right by coin flips). p < 0.05
means the difference is audible to this listener at this seat.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

HELP = ("  a = play A (corrected)   b = play B (bypass)   x = play X\n"
        "  1 = X is A   2 = X is B   q = stop")


def p_value(correct: int, trials: int) -> float:
    """One-sided binomial: P(K >= correct) for K ~ Binomial(trials, 1/2)."""
    if trials <= 0:
        return 1.0
    return sum(math.comb(trials, k) for k in range(correct, trials + 1)) / 2 ** trials


def needed(trials: int, alpha: float = 0.05) -> int:
    """Fewest correct answers out of `trials` with p < alpha."""
    for k in range(trials + 1):
        if p_value(k, trials) < alpha:
            return k
    return trials + 1


@dataclass
class Result:
    trials: int = 0
    correct: int = 0
    answers: list[tuple[str, str]] = field(default_factory=list)   # (X was, answered)

    @property
    def p(self) -> float:
        return p_value(self.correct, self.trials)

    def verdict(self) -> str:
        if not self.trials:
            return "no trials answered"
        s = f"{self.correct}/{self.trials} correct, p = {self.p:.3f}"
        if self.p < 0.05:
            return s + ": you can hear the correction (unlikely to be luck)"
        return s + ": not distinguishable at this trial count (that is a result too)"


def run(dev, trials: int = 16, inp=input, out=print, rng: random.Random | None = None) -> Result:
    rng = rng or random.SystemRandom()
    st = dev.state()
    if not st.profile_valid[st.pair]:
        raise RuntimeError(f"pair {'AB'[st.pair]} has no correction profile: upload one first")
    original = st.corrected
    res = Result()
    out(f"ABX on pair {'AB'[st.pair]}: {trials} trials; {needed(trials)} right gives p < 0.05.")
    out(HELP)
    try:
        for t in range(trials):
            x_is_a = rng.random() < 0.5
            playing = None
            while True:
                cmd = inp(f"trial {t + 1}/{trials}{' [' + playing + ']' if playing else ''} > ").strip().lower()
                if cmd in ("a", "b", "x"):
                    corrected = cmd == "a" or (cmd == "x" and x_is_a)
                    dev.set_corrected(corrected)
                    playing = cmd.upper()
                elif cmd in ("1", "2"):
                    if playing is None:
                        out("  listen first (a, b, x)")
                        continue
                    said_a = cmd == "1"
                    res.trials += 1
                    res.correct += said_a == x_is_a
                    res.answers.append(("A" if x_is_a else "B", "A" if said_a else "B"))
                    break
                elif cmd == "q":
                    raise KeyboardInterrupt
                else:
                    out(HELP)
    except (KeyboardInterrupt, EOFError):
        out("stopped")
    finally:
        dev.set_corrected(original)
    out(res.verdict())
    return res
