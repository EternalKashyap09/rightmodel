"""The load test's arithmetic. The load test itself needs Postgres and Redis."""

from scripts.load_test import percentile, summarise


def test_percentile_uses_the_nearest_rank() -> None:
    values = [float(n) for n in range(100, 0, -1)]
    assert percentile(values, 95) == 95
    assert percentile([7.0], 95) == 7


def test_summary_counts_requests_and_speed() -> None:
    assert summarise([1.0, 2.0, 9.0], 2) == {
        "requests": 3,
        "median_added_ms": 2.0,
        "p95_added_ms": 9.0,
        "requests_per_second": 1.5,
    }
