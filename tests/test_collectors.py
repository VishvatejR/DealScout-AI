from datetime import datetime, timedelta, timezone

import pytest

from dealscout.collectors import authorized_feed
from dealscout.collectors.authorized_feed import AuthorizedFeedCollector, FeedDefinition
from dealscout.collectors.csv_importer import parse_price_csv
from dealscout.collectors.html_parser import parse_product_html
from dealscout.collectors.manual import validate_manual_observation


def test_manual_validation():
    item = validate_manual_observation("99.95", datetime.now(timezone.utc) - timedelta(minutes=1))
    assert item.price_paise == 9995
    with pytest.raises(ValueError):
        validate_manual_observation(0, datetime.now(timezone.utc))
    with pytest.raises(ValueError, match="timezone"):
        validate_manual_observation(10, datetime(2020, 1, 1))


def test_csv_parsing_rejections_and_duplicates():
    csv = """observed_at,price_inr
2026-01-01T10:00:00+05:30,100
2026-01-01T10:00:00+05:30,100
bad-date,90
2026-01-03T10:00:00+05:30,
"""
    result = parse_price_csv(csv)
    assert len(result.valid) == 1
    assert result.duplicate_rows == 1
    assert len(result.rejected) == 2


def test_csv_requires_columns():
    with pytest.raises(ValueError, match="must contain"):
        parse_price_csv("foo,bar\n1,2")


def test_html_schema_and_fallback_parsing():
    schema = '<script type="application/ld+json">{"@type":"Product","name":"Lamp","offers":{"price":"2,499","priceCurrency":"INR"}}</script>'
    assert parse_product_html(schema)[0].price_inr == 2499
    fallback = '<div data-product-name="Keyboard"></div><span data-price-inr="₹1,200"></span>'
    assert parse_product_html(fallback)[0].name == "Keyboard"
    assert parse_product_html("<p>No product here</p>") == []


class FakeResponse:
    status_code = 200
    is_redirect = False
    headers = {}

    def raise_for_status(self):
        return None

    def iter_content(self, _size):
        yield b'[{"product_key":"abc","price_inr":123,"observed_at":"2026-01-01T00:00:00+00:00"}]'


class FakeHTTP:
    def get(self, *_args, **_kwargs):
        return FakeResponse()


def test_authorized_feed_allowlist_and_parsing(monkeypatch):
    monkeypatch.setattr(authorized_feed, "_public_host", lambda _host: True)
    definition = FeedDefinition("vendor", "https://example.com/feed.json", "json", "abc")
    collector = AuthorizedFeedCollector({"vendor": definition}, {"vendor"}, http=FakeHTTP())
    assert collector.collect("vendor").price_inr == 123
    with pytest.raises(PermissionError):
        AuthorizedFeedCollector({"vendor": definition}, set(), http=FakeHTTP()).collect("vendor")


def test_authorized_feed_rejects_private_or_http(monkeypatch):
    definition = FeedDefinition("bad", "http://127.0.0.1/feed", "json", "abc")
    with pytest.raises(PermissionError):
        AuthorizedFeedCollector({"bad": definition}, {"bad"}, http=FakeHTTP()).collect("bad")

