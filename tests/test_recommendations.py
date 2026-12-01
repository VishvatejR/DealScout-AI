from datetime import datetime, timezone

from dealscout.recommendations import recommend


def history(prices):
    return [
        {"observed_at": datetime(2026, 1, index + 1, 10, tzinfo=timezone.utc), "price_paise": price * 100}
        for index, price in enumerate(prices)
    ]


def test_no_data_and_too_few_days():
    assert recommend([]).decision == "INSUFFICIENT DATA"
    assert recommend(history([100] * 7)).decision == "INSUFFICIENT DATA"


def test_target_equality_is_buy_before_history_requirement():
    result = recommend(history([100]), target_price_paise=10000)
    assert result.decision == "BUY"
    assert "Rule 2" in result.triggered_rule


def test_exactly_ten_percent_below_prior_median_is_buy():
    result = recommend(history([100] * 7 + [90]))
    assert result.decision == "BUY"
    assert result.statistics.previous_daily_count == 7


def test_wait_when_buy_conditions_are_not_met():
    assert recommend(history([100] * 7 + [95])).decision == "WAIT"


def test_same_day_current_values_not_in_baseline():
    values = history([100] * 7)
    values.extend(
        [
            {"observed_at": datetime(2026, 1, 8, 9, tzinfo=timezone.utc), "price_paise": 10000},
            {"observed_at": datetime(2026, 1, 8, 18, tzinfo=timezone.utc), "price_paise": 9000},
        ]
    )
    result = recommend(values)
    assert result.statistics.previous_daily_count == 7
    assert result.decision == "BUY"

