from datetime import datetime, timedelta, timezone

import pytest

from dealscout.analytics import calculate_statistics, price_trend


def point(day, price, hour=10):
    return {"observed_at": datetime(2026, 1, day, hour, tzinfo=timezone.utc), "price_paise": price * 100}


def test_statistics_and_formulas():
    stats = calculate_statistics([point(1, 100), point(2, 120), point(3, 90)], 80 * 100)
    assert stats.current_paise == 9000
    assert stats.previous_paise == 12000
    assert stats.mean_paise == pytest.approx(10333.333)
    assert stats.median_paise == 10000
    assert stats.minimum_paise == 9000
    assert stats.maximum_paise == 12000
    assert stats.population_stddev_paise == pytest.approx(1247.219)
    assert stats.latest_reduction_pct == 25
    assert stats.historical_median_paise == 11000
    assert stats.below_historical_median_pct == pytest.approx(18.181818)
    assert stats.target_distance_pct == 12.5


def test_current_date_is_excluded_and_last_prior_daily_value_used():
    values = [point(1, 100, 9), point(1, 110, 17), point(2, 80, 9), point(2, 70, 18)]
    stats = calculate_statistics(values)
    assert stats.previous_daily_count == 1
    assert stats.historical_median_paise == 11000


def test_empty_one_observation_and_trends():
    assert calculate_statistics([]).current_paise is None
    assert calculate_statistics([point(1, 100)]).previous_paise is None
    assert price_trend([point(1, 100)]) == "insufficient"
    assert price_trend([point(1, 100), point(2, 110)]) == "increasing"
