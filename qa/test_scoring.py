import pytest

from assessments.models import Result
from assessments.services import breakdown, calculate_scores


@pytest.mark.parametrize(
    "choices, points, percentages",
    [
        (["people"], [0, 0, 0, 1], [100, 0, 0, 0]),
        (["tech", "science", "tech"], [2, 1, 0, 0], [67, 33, 0, 0]),
        (["science", "design", "people", "tech"], [1, 1, 1, 1], [25, 25, 25, 25]),
        (["design", "design", "people", "people"], [0, 0, 2, 2], [50, 50, 0, 0]),
    ],
    ids=["one-answer", "rounded", "four-way-tie", "two-way-tie"],
)
def test_points_and_percentages(choices, points, percentages):
    scores = calculate_scores({key: 1} for key in choices)
    assert scores == dict(zip(("tech", "science", "design", "people"), points, strict=True))
    assert sum(scores.values()) == len(choices)
    rows = breakdown(Result(scores=scores))
    assert [row["percent"] for row in rows] == percentages


@pytest.mark.parametrize(
    "weight",
    [{"tech": 0}, {"design": -1}, {"design": True}, {"tech": 1, "people": 1}, {"unknown": 1}],
    ids=["zero", "negative", "boolean", "two-directions", "unknown"],
)
def test_invalid_weight_does_not_produce_a_partial_score(weight):
    with pytest.raises(ValueError):
        calculate_scores([{"tech": 1}, weight])


@pytest.mark.parametrize("scores", [None, {"design": "2"}, {"tech": -2}, {"legacy": 3}])
def test_unusable_historical_scores_have_no_recommendations(scores):
    assert breakdown(Result(scores=scores)) == []
