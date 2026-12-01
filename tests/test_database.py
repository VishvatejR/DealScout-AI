from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from dealscout.database import (
    add_observation,
    create_product,
    database_error_message,
    delete_product,
    get_observations,
    update_product,
)
from dealscout.models import Product


def test_crud_and_duplicate_prevention(session):
    product = create_product(session, name="Test Phone", target_price_inr="999.99")
    timestamp = datetime.now(timezone.utc) - timedelta(days=1)
    first, inserted = add_observation(
        session, product_id=product.id, price_inr=1000, observed_at=timestamp, data_source="test"
    )
    second, inserted_again = add_observation(
        session, product_id=product.id, price_inr=1000, observed_at=timestamp, data_source="other"
    )
    assert inserted is True
    assert inserted_again is False
    assert first.id == second.id
    assert product.target_price_paise == 99_999
    assert len(get_observations(session, product.id)) == 1
    assert delete_product(session, product.id) is True
    assert session.get(Product, product.id) is None


def test_database_persists_between_sessions(engine):
    with Session(engine) as first:
        create_product(first, name="Persistent item")
        first.commit()
    with Session(engine) as second:
        assert second.scalar(select(Product).where(Product.name == "Persistent item")) is not None


def test_monitoring_restricted_to_supported_collectors(session):
    import pytest

    with pytest.raises(ValueError, match="Monitoring"):
        create_product(session, name="Unsafe", monitoring_enabled=True, collection_type="manual")


def test_product_update_preserves_precision_and_validates_name(session):
    import pytest

    product = create_product(session, name="Old", target_price_inr=10)
    update_product(
        session,
        product,
        name=" Updated ",
        category=" Audio ",
        marketplace=" Demo ",
        product_url=" https://example.test/item ",
        target_price_inr="999.99",
    )
    assert product.name == "Updated"
    assert product.category == "Audio"
    assert product.marketplace == "Demo"
    assert product.product_url == "https://example.test/item"
    assert product.target_price_paise == 99_999
    with pytest.raises(ValueError, match="name"):
        update_product(
            session,
            product,
            name=" ",
            category="Audio",
            marketplace="Demo",
            product_url=None,
            target_price_inr=None,
        )


def test_database_errors_are_sanitized():
    error = RuntimeError(
        "password authentication failed for user postgres.secret at postgresql://user:password@host/database"
    )
    message = database_error_message(error)
    assert "authentication failed" in message
    assert "postgresql://" not in message
    assert "secret" not in message
