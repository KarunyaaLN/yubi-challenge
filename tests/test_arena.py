import math

from mm.runner.arena import bradley_terry


def test_bradley_terry_matches_the_closed_form_for_two_players():
    # 9 wins of 10 for A; with half a pseudo-win and half a pseudo-loss each, A:B = 9.5:1.5
    r = bradley_terry(["A", "B"], {("A", "B"): (9, 0, 1)})
    assert math.isclose(r["A"] - r["B"], 400 * math.log10(9.5 / 1.5), rel_tol=1e-6)
    assert math.isclose((r["A"] + r["B"]) / 2, 1500, rel_tol=1e-9)


def test_bradley_terry_is_symmetric_and_transitive():
    even = bradley_terry(["A", "B"], {("A", "B"): (5, 0, 5)})
    assert math.isclose(even["A"], even["B"])
    chain = bradley_terry(["A", "B", "C"], {("A", "B"): (8, 0, 2), ("B", "C"): (8, 0, 2), ("A", "C"): (10, 0, 0)})
    assert chain["A"] > chain["B"] > chain["C"]
    draws = bradley_terry(["A", "B"], {("A", "B"): (0, 6, 0)})
    assert math.isclose(draws["A"], draws["B"])
