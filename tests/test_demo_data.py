from sqlalchemy import func, select

from dealscout.database import create_product
from dealscout.demo_data import load_demo_data, remove_demo_data
from dealscout.models import Alert, PriceObservation, Product


def test_demo_idempotency_and_isolation(session):
    user = create_product(session, name="User product")
    first = load_demo_data(session)
    second = load_demo_data(session)
    assert first["products_created"] == 6
    assert first["observations_created"] == 365
    assert first["alerts_created"] >= 1
    assert second == {"products_created": 0, "observations_created": 0, "alerts_created": 0}
    assert session.scalar(select(func.count()).select_from(Product).where(Product.is_synthetic.is_(True))) == 6
    assert session.scalar(select(func.count()).select_from(Alert).where(Alert.is_synthetic.is_(True))) >= 1
    assert remove_demo_data(session) == 6
    assert session.get(Product, user.id) is not None
