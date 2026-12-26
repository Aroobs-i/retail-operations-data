"""Tested business questions exposed as an API. The AI copilot will use these."""
import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from sqlalchemy import URL, create_engine, text

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
engine = create_engine(URL.create(
    "postgresql+psycopg", username="postgres", password=os.environ["DB_PASSWORD"],
    host="localhost", port=int(os.getenv("DB_PORT", "5432")), database="retail_copilot"))
app = FastAPI(title="Retail Operations Copilot API")


def query(sql, **params):
    """Run a fixed query. Values are passed separately, which blocks SQL injection."""
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(text(sql), params).mappings()]


@app.get("/stockout-risk")
def get_stockout_risk(store_id: int | None = None):
    """Products whose stock will not cover the forecast demand during the delivery wait."""
    return query("""
        WITH latest AS (SELECT MAX(stock_date) AS d FROM inventory)
        SELECT s.store_name, p.product_name, i.closing_stock AS current_stock,
               sp.lead_time_days,
               ROUND(SUM(f.predicted_units)::numeric, 1) AS demand_before_delivery
        FROM inventory i
        JOIN latest ON i.stock_date = latest.d
        JOIN stores s USING (store_id)
        JOIN products p USING (product_id)
        JOIN suppliers sp USING (supplier_id)
        JOIN forecasts f
          ON f.store_id = i.store_id AND f.product_id = i.product_id
         AND f.forecast_date <= latest.d + sp.lead_time_days
        WHERE CAST(:store_id AS int) IS NULL OR i.store_id = :store_id
        GROUP BY s.store_name, p.product_name, i.closing_stock, sp.lead_time_days
        HAVING i.closing_stock < SUM(f.predicted_units)
        ORDER BY i.closing_stock / SUM(f.predicted_units)
    """, store_id=store_id)


@app.get("/waste")
def get_waste_by_category(store_id: int | None = None):
    """Units and cost of waste for each category, for all dates."""
    return query("""
        SELECT p.category, SUM(w.quantity) AS units_wasted,
               ROUND(SUM(w.quantity * p.cost_price)) AS waste_cost_rs
        FROM waste w JOIN products p USING (product_id)
        WHERE CAST(:store_id AS int) IS NULL OR w.store_id = :store_id
        GROUP BY p.category ORDER BY waste_cost_rs DESC
    """, store_id=store_id)


@app.get("/targets")
def get_sales_vs_target(year: int, month: int):
    """Each store's revenue against its target for one month."""
    return query("""
        WITH actual AS (
            SELECT store_id, SUM(quantity * unit_price) AS revenue FROM sales
            WHERE sale_date >= make_date(:year, :month, 1)
              AND sale_date < make_date(:year, :month, 1) + INTERVAL '1 month'
            GROUP BY store_id),
        goal AS (
            SELECT store_id, SUM(sales_target) AS target FROM targets
            WHERE target_month = make_date(:year, :month, 1) GROUP BY store_id)
        SELECT s.store_name, ROUND(a.revenue) AS revenue_rs, ROUND(g.target) AS target_rs,
               ROUND(100 * a.revenue / g.target, 1) AS achieved_pct
        FROM actual a JOIN goal g USING (store_id) JOIN stores s USING (store_id)
        ORDER BY achieved_pct DESC
    """, year=year, month=month)
