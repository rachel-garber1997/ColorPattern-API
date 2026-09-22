from app.utils.scoring import score_guess


def test_all_correct():
    assert score_guess([1, 2, 3, 4], [1, 2, 3, 4]) == (4, 4)


def test_none_correct():
    assert score_guess([1, 2, 3, 4], [5, 6, 5, 6]) == (0, 0)


def test_duplicates_in_answer_only_count_once_each():
    # Answer has three 5s; a guess with a single 5 in the wrong spot should
    # only ever match once, not three times.
    assert score_guess([4, 5, 3, 5, 5], [5, 6, 6, 6, 6]) == (1, 0)


def test_duplicates_in_guess_capped_by_answer_supply():
    # From the worked example: guess has two 4s but the answer only has
    # one, so only one of them can count toward colors_correct.
    assert score_guess([4, 5, 3, 5, 5], [4, 5, 3, 4, 6]) == (3, 3)


def test_matches_confirmed_worked_example():
    assert score_guess([4, 5, 3, 5, 5], [4, 5, 3, 5, 6]) == (4, 4)


def test_colors_correct_never_less_than_correct_spot():
    colors_correct, correct_spot = score_guess([1, 1, 2, 2], [1, 2, 1, 2])
    assert colors_correct >= correct_spot
    assert (colors_correct, correct_spot) == (4, 2)
