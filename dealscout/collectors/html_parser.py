"""Parse authorized uploaded HTML using schema.org or documented selectors."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from bs4 import BeautifulSoup


@dataclass(frozen=True)
class ParsedProduct:
    name: str
    price_inr: Decimal
    currency: str = "INR"
    selector: str = ""


def _price(value: object) -> Decimal | None:
    if value is None:
        return None
    cleaned = re.sub(r"[^0-9.]", "", str(value).replace(",", ""))
    try:
        parsed = Decimal(cleaned)
        return parsed if parsed > 0 else None
    except (InvalidOperation, ValueError):
        return None


def _json_products(node: object) -> list[dict]:
    if isinstance(node, list):
        return [item for part in node for item in _json_products(part)]
    if not isinstance(node, dict):
        return []
    if node.get("@type") == "Product" or "Product" in node.get("@type", []):
        return [node]
    graph = node.get("@graph", [])
    return _json_products(graph)


def parse_product_html(content: bytes | str) -> list[ParsedProduct]:
    html = content.decode("utf-8", errors="replace") if isinstance(content, bytes) else content
    soup = BeautifulSoup(html, "html.parser")
    found: list[ParsedProduct] = []

    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.string or script.get_text())
        except (json.JSONDecodeError, TypeError):
            continue
        for product in _json_products(data):
            offers = product.get("offers", {})
            offers = offers[0] if isinstance(offers, list) and offers else offers
            if not isinstance(offers, dict):
                continue
            amount = _price(offers.get("price") or offers.get("lowPrice"))
            name = str(product.get("name", "")).strip()
            currency = str(offers.get("priceCurrency", "INR")).upper()
            if name and amount and currency == "INR":
                found.append(ParsedProduct(name, amount, currency, "schema.org Product/Offer"))

    if not found:
        name_node = soup.select_one("[data-product-name], .product-name, #product-name")
        price_node = soup.select_one("[data-price-inr], .price-inr, #price-inr")
        if name_node and price_node:
            name = name_node.get("data-product-name") or name_node.get_text(" ", strip=True)
            raw = price_node.get("data-price-inr") or price_node.get_text(" ", strip=True)
            amount = _price(raw)
            if name and amount:
                found.append(ParsedProduct(str(name).strip(), amount, "INR", "documented data attributes/CSS"))
    return found

