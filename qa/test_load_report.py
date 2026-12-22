import pytest

from qa.load_report import summarize


@pytest.fixture
def series():
    return [
        {"round": str(cycle), "workers": str(workers), "sample": str(i),
         "status": "ok", "requests": "12", "batch_ms": "8000",
         "flow_ms": str(9000 if not cycle else 8 * (cycle - 1) + i),
         **dict.fromkeys(("dashboard", "start", "finish", "result", "pdf"), "0.1")}
        for cycle, levels in enumerate(((4,), (1, 2, 4), (2, 4, 1), (4, 1, 2)))
        for workers in levels for i in range(1, 5 if not cycle else 9)
    ]


def test_load_math_excludes_warmup_and_counts_each_batch_once(series):
    reports = list(summarize(series))
    assert [r["workers"] for r in reports] == [1, 2, 4]
    for result in reports:
        assert result["flows"] == 24
        assert result["flows/s"] == 1
        assert result["median_ms"] == 12.5
        assert result["p95_ms"] == 23


@pytest.mark.parametrize("field,value", [
    ("status", "failed"), ("requests", "11"), ("sample", "7"),
    ("batch_ms", "8001"), ("flow_ms", "nan"),
])
def test_invalid_series_cannot_be_reported_as_success(series, field, value):
    series[-1][field] = value
    with pytest.raises(ValueError):
        list(summarize(series))
