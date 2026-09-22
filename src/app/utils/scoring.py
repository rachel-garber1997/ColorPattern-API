from __future__ import annotations

from collections import Counter


def score_guess(answer: list[int], guess: list[int]) -> tuple[int, int]:
    """Score a guess against the answer.

    Returns (colors_correct, correct_spot):
    - correct_spot: positions where guess[i] == answer[i].
    - colors_correct: multiset intersection of guess and answer, so a
      duplicate value only counts as many times as it actually appears in
      the answer (not simply "is this value present anywhere"). This
      already includes the exact-position matches, so
      colors_correct >= correct_spot always.
    """
    correct_spot = sum(1 for a, g in zip(answer, guess, strict=True) if a == g)
    colors_correct = sum((Counter(guess) & Counter(answer)).values())
    return colors_correct, correct_spot
