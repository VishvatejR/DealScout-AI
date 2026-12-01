"""DealScout AI Streamlit application."""
from __future__ import annotations

from datetime import datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import func, select

from config import get_settings
from dealscout.alerts import acknowledge_alert, evaluate_target_alert
from dealscout.analytics import calculate_statistics
from dealscout.collectors.csv_importer import EXAMPLE_CSV, parse_price_csv
from dealscout.collectors.html_parser import parse_product_html
from dealscout.collectors.manual import validate_manual_observation
from dealscout.database import (
    add_observation,
    create_product,
    delete_product,
    get_engine,
    get_observations,
    init_db,
    list_products,
    paise_to_inr,
    session_scope,
    update_product,
    database_error_message,
)
from dealscout.demo_data import load_demo_data, remove_demo_data
from dealscout.llm import generate_explanation
from dealscout.models import Alert, LLMUsage, MonitoringRun, PriceObservation, Product
from dealscout.recommendations import recommend

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parent


def money(paise: int | float | None) -> str:
    return "—" if paise is None else f"₹{float(paise) / 100:,.2f}"


def display_time(value: datetime | None) -> str:
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")


def latest_observation(session, product_id: int) -> PriceObservation | None:
    return session.scalar(
        select(PriceObservation)
        .where(PriceObservation.product_id == product_id)
        .order_by(PriceObservation.observed_at.desc(), PriceObservation.id.desc())
        .limit(1)
    )


def recommendation_badge(decision: str) -> str:
    icon = {"BUY": "🟢", "WAIT": "🟠", "INSUFFICIENT DATA": "⚪"}.get(decision, "⚪")
    return f"{icon} {decision}"


def overview(session) -> None:
    st.header("Overview")
    products = list_products(session)
    unread = session.scalar(select(func.count()).select_from(Alert).where(Alert.acknowledged.is_(False))) or 0
    observations = session.scalar(select(func.count()).select_from(PriceObservation)) or 0
    buy_count = 0
    drops: list[tuple[str, float]] = []
    for product in products:
        history = get_observations(session, product.id)
        rec = recommend(history, product.target_price_paise)
        buy_count += rec.decision == "BUY"
        if rec.statistics.latest_reduction_pct and rec.statistics.latest_reduction_pct > 0:
            drops.append((product.name, rec.statistics.latest_reduction_pct))
    cols = st.columns(4)
    cols[0].metric("Tracked products", len(products))
    cols[1].metric("BUY opportunities", buy_count)
    cols[2].metric("Unread alerts", unread)
    cols[3].metric("Recorded observations", observations)
    if not products:
        st.info("Your watchlist is empty. Add a product in Watchlist or load fictional demo data in Data collection.")
    else:
        left, right = st.columns([3, 2])
        with left:
            st.subheader("Largest latest price reductions")
            if drops:
                drop_frame = pd.DataFrame(sorted(drops, key=lambda item: item[1], reverse=True)[:5], columns=["Product", "Reduction %"])
                st.dataframe(drop_frame, hide_index=True, width="stretch")
            else:
                st.caption("No latest-observation reductions are currently recorded.")
        with right:
            st.subheader("Monitoring")
            last_run = session.scalar(select(MonitoringRun).order_by(MonitoringRun.started_at.desc()).limit(1))
            if last_run:
                st.write(f"Last run: **{last_run.status}**")
                st.caption(display_time(last_run.completed_at or last_run.started_at))
            else:
                st.caption("No scheduled monitoring run has been recorded.")
    st.caption("Prices shown are recorded observations, not live marketplace quotes.")


def watchlist(session) -> None:
    st.header("Watchlist")
    with st.expander("Add a product", expanded=not bool(list_products(session))):
        with st.form("add_product", clear_on_submit=True):
            c1, c2 = st.columns(2)
            name = c1.text_input("Product name")
            category = c2.text_input("Category", value="Other")
            marketplace = c1.text_input("Marketplace", value="Manual")
            product_url = c2.text_input("Product URL (stored only; never scraped automatically)")
            target = c1.number_input("Target price (INR, 0 means none)", min_value=0.0, step=100.0)
            if st.form_submit_button("Add product", type="primary"):
                try:
                    create_product(
                        session,
                        name=name,
                        category=category,
                        marketplace=marketplace,
                        product_url=product_url or None,
                        target_price_inr=target or None,
                        collection_type="manual",
                    )
                    session.commit()
                    st.success("Product added.")
                    st.rerun()
                except Exception as exc:
                    session.rollback()
                    st.error(f"Could not add product: {exc}")

    products = list_products(session)
    if not products:
        st.info("No products yet.")
        return
    c1, c2 = st.columns(2)
    search = c1.text_input("Search", placeholder="Name, category, or marketplace").lower().strip()
    categories = sorted({product.category for product in products})
    selected_category = c2.selectbox("Category", ["All"] + categories)
    filtered = [
        product
        for product in products
        if (not search or search in f"{product.name} {product.category} {product.marketplace}".lower())
        and (selected_category == "All" or product.category == selected_category)
    ]
    rows = []
    for product in filtered:
        history = get_observations(session, product.id)
        stats = calculate_statistics(history, product.target_price_paise)
        rec = recommend(history, product.target_price_paise)
        rows.append(
            {
                "Product": ("[DEMO] " if product.is_synthetic else "") + product.name,
                "Category": product.category,
                "Marketplace": product.marketplace,
                "Current": money(stats.current_paise),
                "Historic min": money(stats.minimum_paise),
                "Historic max": money(stats.maximum_paise),
                "Latest reduction": "—" if stats.latest_reduction_pct is None else f"{stats.latest_reduction_pct:.1f}%",
                "Recommendation": rec.decision,
                "Target": money(product.target_price_paise),
                "Last recorded": display_time(history[-1].observed_at if history else None),
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    selected = st.selectbox("Manage product", filtered, format_func=lambda product: product.name)
    with st.expander(f"Edit or delete: {selected.name}"):
        with st.form(f"edit_{selected.id}"):
            c1, c2 = st.columns(2)
            edit_name = c1.text_input("Name", value=selected.name)
            edit_category = c2.text_input("Category", value=selected.category)
            edit_marketplace = c1.text_input("Marketplace", value=selected.marketplace)
            edit_target = c2.number_input(
                "Target price (INR, 0 means none)", min_value=0.0, value=paise_to_inr(selected.target_price_paise) or 0.0
            )
            edit_url = st.text_input("Product URL", value=selected.product_url or "")
            if st.form_submit_button("Save changes"):
                try:
                    update_product(
                        session,
                        selected,
                        name=edit_name,
                        category=edit_category,
                        marketplace=edit_marketplace,
                        product_url=edit_url,
                        target_price_inr=edit_target,
                    )
                    current = latest_observation(session, selected.id)
                    if current:
                        evaluate_target_alert(session, selected, current)
                    session.commit()
                    st.success("Product updated.")
                    st.rerun()
                except Exception as exc:
                    session.rollback()
                    st.error(f"Could not update product: {exc}")
        confirm = st.checkbox("I understand this permanently deletes this product and its history", key=f"confirm_{selected.id}")
        if st.button("Delete product", disabled=not confirm, key=f"delete_{selected.id}"):
            delete_product(session, selected.id)
            session.commit()
            st.success("Product deleted.")
            st.rerun()


def product_details(session) -> None:
    st.header("Product details")
    products = list_products(session)
    if not products:
        st.info("Add a product first.")
        return
    product = st.selectbox("Product", products, format_func=lambda item: ("[DEMO] " if item.is_synthetic else "") + item.name)
    history = get_observations(session, product.id)
    if not history:
        st.info("No price observations have been recorded for this product.")
        return
    min_date, max_date = history[0].observed_at.date(), history[-1].observed_at.date()
    chosen = st.date_input("Chart date range", value=(min_date, max_date), min_value=min_date, max_value=max_date)
    if isinstance(chosen, tuple) and len(chosen) == 2:
        filtered = [item for item in history if chosen[0] <= item.observed_at.date() <= chosen[1]]
    else:
        filtered = history
    stats = calculate_statistics(history, product.target_price_paise)
    rec = recommend(history, product.target_price_paise)
    cols = st.columns(5)
    cols[0].metric("Current recorded", money(stats.current_paise))
    cols[1].metric("Previous", money(stats.previous_paise))
    cols[2].metric("Historical min", money(stats.minimum_paise))
    cols[3].metric("Historical max", money(stats.maximum_paise))
    cols[4].metric("Latest reduction", "—" if stats.latest_reduction_pct is None else f"{stats.latest_reduction_pct:.1f}%")
    st.subheader(recommendation_badge(rec.decision))
    st.write(rec.explanation)
    st.caption(f"{rec.triggered_rule}. {rec.limitations}")
    if product.is_synthetic:
        st.warning("Synthetic demo data — these are simulated prices for a fictional product.")

    frame = pd.DataFrame(
        {
            "Recorded at": [item.observed_at for item in filtered],
            "Price (INR)": [item.price_paise / 100 for item in filtered],
            "Source": [item.data_source for item in filtered],
        }
    )
    figure = go.Figure(go.Scatter(x=frame["Recorded at"], y=frame["Price (INR)"], mode="lines+markers", name="Recorded price"))
    if product.target_price_paise:
        figure.add_hline(y=product.target_price_paise / 100, line_dash="dash", line_color="#DC2626", annotation_text="Target")
    figure.update_layout(margin=dict(l=10, r=10, t=35, b=10), yaxis_title="INR", hovermode="x unified")
    st.plotly_chart(figure, width="stretch")
    c1, c2, c3 = st.columns(3)
    c1.metric("Mean", money(stats.mean_paise))
    c2.metric("Median", money(stats.median_paise))
    c3.metric("Observations / days", f"{stats.observation_count} / {stats.distinct_date_count}")
    with st.expander("Observation sources"):
        st.dataframe(frame.sort_values("Recorded at", ascending=False), hide_index=True, width="stretch")

    if st.button("Generate AI explanation", type="primary"):
        latest = history[-1]
        facts = {
            "current_price_inr": paise_to_inr(stats.current_paise),
            "previous_price_inr": paise_to_inr(stats.previous_paise),
            "historical_median_inr": (
                float(stats.historical_median_paise) / 100 if stats.historical_median_paise is not None else None
            ),
            "historical_min_inr": paise_to_inr(stats.minimum_paise),
            "historical_max_inr": paise_to_inr(stats.maximum_paise),
            "latest_price_reduction_pct": stats.latest_reduction_pct,
            "target_price_inr": paise_to_inr(product.target_price_paise),
            "observation_count": stats.observation_count,
            "recommendation": rec.decision,
            "triggered_rule": rec.triggered_rule,
            "data_source": latest.data_source,
            "recorded_at_utc": latest.observed_at,
        }
        result = generate_explanation(session, facts, rec.explanation, get_settings())
        session.commit()
        st.info(result.text)
        st.caption(f"Source: {result.source} · Provider: {result.provider} · Model: {result.model}" + (" · cached" if result.cached else ""))
        if result.error:
            st.warning(result.error)


def data_collection(session) -> None:
    st.header("Data collection")
    products = [product for product in list_products(session) if not product.is_synthetic]
    manual_tab, csv_tab, html_tab, demo_tab = st.tabs(["Manual entry", "CSV import", "HTML upload", "Demo data"])
    with manual_tab:
        if not products:
            st.info("Add a non-demo product to enter a genuine observation.")
        else:
            with st.form("manual_entry", clear_on_submit=True):
                product = st.selectbox("Product", products, format_func=lambda item: item.name, key="manual_product")
                price = st.number_input("Observed price (INR)", min_value=0.01, step=1.0)
                c1, c2 = st.columns(2)
                day = c1.date_input("Observation date", value=datetime.now(IST).date())
                clock = c2.time_input("Observation time (IST)", value=datetime.now(IST).time().replace(second=0, microsecond=0))
                source = st.text_input("Source description", value="manual")
                if st.form_submit_button("Save observation", type="primary"):
                    try:
                        timestamp = datetime.combine(day, clock, tzinfo=IST)
                        validated = validate_manual_observation(price, timestamp, source)
                        observation, inserted = add_observation(
                            session,
                            product_id=product.id,
                            price_inr=validated.price_paise / 100,
                            observed_at=validated.observed_at,
                            data_source=validated.data_source,
                        )
                        if inserted:
                            evaluate_target_alert(session, product, observation)
                        session.commit()
                        st.success("Observation saved." if inserted else "That exact observation already exists; nothing was added.")
                    except Exception as exc:
                        session.rollback()
                        st.error(str(exc))
    with csv_tab:
        st.download_button("Download example CSV", EXAMPLE_CSV, "sample_prices.csv", "text/csv")
        if not products:
            st.info("Add a non-demo product before importing history.")
        else:
            csv_product = st.selectbox("Product", products, format_func=lambda item: item.name, key="csv_product")
            uploaded = st.file_uploader("CSV with observed_at and price_inr", type=["csv"], key="csv_upload")
            if uploaded and st.button("Validate and import CSV"):
                try:
                    result = parse_price_csv(uploaded.getvalue())
                    imported = skipped = 0
                    latest_added = None
                    for item in result.valid:
                        observation, inserted = add_observation(
                            session,
                            product_id=csv_product.id,
                            price_inr=item.price_paise / 100,
                            observed_at=item.observed_at,
                            data_source=item.data_source,
                        )
                        imported += int(inserted)
                        skipped += int(not inserted)
                        if inserted and (latest_added is None or observation.observed_at > latest_added.observed_at):
                            latest_added = observation
                    # Imports evaluate only the resulting latest price, avoiding retrospective alert floods.
                    latest = latest_observation(session, csv_product.id)
                    if latest:
                        evaluate_target_alert(session, csv_product, latest)
                    session.commit()
                    st.success(f"Imported {imported}; skipped {skipped + result.duplicate_rows}; rejected {len(result.rejected)}.")
                    if result.rejected:
                        st.dataframe(pd.DataFrame(result.rejected), hide_index=True)
                except Exception as exc:
                    session.rollback()
                    st.error(str(exc))
    with html_tab:
        st.caption("Parses only HTML you are authorized to process. This is not live Amazon integration.")
        html_file = st.file_uploader("Authorized HTML document", type=["html", "htm"], key="html_upload")
        if html_file:
            parsed = parse_product_html(html_file.getvalue())
            if not parsed:
                st.warning("No supported schema.org Product/Offer or documented product selectors were found.")
            else:
                st.dataframe(pd.DataFrame([{"Name": item.name, "Price": f"₹{item.price_inr:,.2f}", "Method": item.selector} for item in parsed]), hide_index=True)
                st.info("Preview only. Select a watchlist product below to store the first extracted price.")
                if products:
                    html_product = st.selectbox("Store against", products, format_func=lambda item: item.name, key="html_product")
                    if st.button("Store extracted observation"):
                        item = parsed[0]
                        observation, inserted = add_observation(
                            session,
                            product_id=html_product.id,
                            price_inr=item.price_inr,
                            observed_at=datetime.now(timezone.utc),
                            data_source="authorized_html_upload",
                        )
                        if inserted:
                            evaluate_target_alert(session, html_product, observation)
                        session.commit()
                        st.success("Extracted observation stored." if inserted else "Duplicate observation skipped.")
    with demo_tab:
        st.warning("Demo prices are reproducible simulations for fictional products and are labelled throughout the app.")
        c1, c2 = st.columns(2)
        if c1.button("Load demo data", type="primary"):
            result = load_demo_data(session)
            session.commit()
            st.success(
                f"Created {result['products_created']} products, {result['observations_created']} observations, "
                f"and {result['alerts_created']} current target alerts. Re-running is safe."
            )
            st.rerun()
        confirm = c2.checkbox("Confirm removal of synthetic demo data")
        if c2.button("Remove demo data", disabled=not confirm):
            count = remove_demo_data(session)
            session.commit()
            st.success(f"Removed {count} synthetic demo products. User-entered data was untouched.")
            st.rerun()


def alerts_page(session) -> None:
    st.header("Alerts")
    alerts = list(session.scalars(select(Alert).order_by(Alert.acknowledged, Alert.triggered_at.desc())))
    if not alerts:
        st.info("No target-price crossings have been recorded.")
        return
    for alert in alerts:
        product = session.get(Product, alert.product_id)
        observation = session.get(PriceObservation, alert.observation_id)
        with st.container(border=True):
            c1, c2, c3 = st.columns([3, 2, 1])
            c1.subheader(("[DEMO] " if alert.is_synthetic else "") + (product.name if product else "Deleted product"))
            c1.write(f"Recorded {money(alert.observed_price_paise)} at or below target {money(alert.target_price_paise)}")
            c2.write(display_time(alert.triggered_at))
            c2.caption(f"Source: {observation.data_source if observation else 'unavailable'}")
            c3.write("Acknowledged" if alert.acknowledged else "Unread")
            if not alert.acknowledged and c3.button("Acknowledge", key=f"ack_{alert.id}"):
                acknowledge_alert(session, alert.id)
                session.commit()
                st.rerun()


def settings_page(session) -> None:
    st.header("Settings & system information")
    settings = get_settings()
    backend = "PostgreSQL (TLS required)" if settings.is_remote_database else "SQLite (local development)"
    st.subheader("Runtime")
    st.write(f"Database backend: **{backend}**")
    st.write(f"Environment: **{settings.app_env}**")
    st.write(f"Scheduled monitoring switch: **{'enabled' if settings.monitoring_enabled else 'disabled'}**")
    st.subheader("AI explanation")
    st.write(f"Provider: **{settings.llm_provider}** · Model: **{settings.llm_model}**")
    last_success = session.scalar(
        select(LLMUsage)
        .where(
            LLMUsage.provider == settings.llm_provider,
            LLMUsage.model == settings.llm_model,
            LLMUsage.status == "success",
        )
        .order_by(LLMUsage.requested_at.desc())
        .limit(1)
    )
    if last_success:
        st.success(f"Provider/model verified by a successful request at {display_time(last_success.requested_at)}.")
    elif settings.llm_api_key:
        st.info("An API key is configured. Provider/model availability is verified when you request an explanation.")
    else:
        st.warning(f"No {settings.llm_provider.title()} API key is configured. Explanations use the deterministic fallback.")
    st.write(f"Local safety budget: **{settings.llm_max_requests_per_day} requests/day**")
    st.subheader("Data-source limitations")
    st.markdown(
        "- Stored prices are historical observations, not guaranteed live quotes.\n"
        "- Product URLs are never automatically scraped.\n"
        "- Automated collection supports only synthetic demo products or server-allowlisted HTTPS feeds.\n"
        "- Deploy privately first: this app has no built-in multi-user authentication."
    )


def main() -> None:
    st.set_page_config(page_title="DealScout AI", page_icon="🔎", layout="wide")
    st.markdown(
        """<style>
        .block-container {padding-top: 1.6rem; padding-bottom: 3rem; max-width: 1280px;}
        [data-testid="stMetric"] {background: white; border: 1px solid #E2E8F0; padding: 1rem; border-radius: .75rem;}
        h1, h2, h3 {letter-spacing: -0.02em;}
        </style>""",
        unsafe_allow_html=True,
    )
    try:
        settings = get_settings()
        engine = get_engine(settings.database_url, settings.database_schema)
        if settings.database_auto_init:
            init_db(engine, settings.database_schema)
    except Exception as exc:
        st.error(database_error_message(exc) + " DealScout will not substitute temporary storage.")
        st.stop()
    st.sidebar.title("🔎 DealScout AI")
    st.sidebar.caption("Transparent price decision support")
    page = st.sidebar.radio(
        "Navigation", ["Overview", "Watchlist", "Product details", "Data collection", "Alerts", "Settings"]
    )
    st.sidebar.divider()
    st.sidebar.caption("Recorded prices ≠ live prices. Recommendations are deterministic heuristics, not forecasts.")
    with session_scope(engine) as session:
        {
            "Overview": overview,
            "Watchlist": watchlist,
            "Product details": product_details,
            "Data collection": data_collection,
            "Alerts": alerts_page,
            "Settings": settings_page,
        }[page](session)


if __name__ == "__main__":
    main()
