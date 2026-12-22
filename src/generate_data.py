"""Simulate two years of a 12-store grocery chain and load it into PostgreSQL.

All data is synthetic. The assumptions are written as comments below.
"""
import os
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
from dotenv import load_dotenv

rng = np.random.default_rng(42)  # fixed seed: same data on every run
dates = pd.date_range("2025-01-01", "2026-11-30")
ROOT = Path(__file__).resolve().parent.parent

# ---------- 1. Stores, suppliers, products ----------
cities = ["Rawalpindi", "Rawalpindi", "Rawalpindi", "Islamabad", "Islamabad", "Islamabad",
          "Lahore", "Lahore", "Lahore", "Karachi", "Karachi", "Karachi"]
stores = pd.DataFrame({
    "store_id": range(1, 13),
    "store_name": [f"Store {i:02d} {city}" for i, city in enumerate(cities, 1)],
    "city": cities,
})
store_size = rng.uniform(0.7, 1.4, len(stores))  # some stores are busier

suppliers = pd.DataFrame(
    [(1, "Dairy supplier", 1), (2, "Bakery supplier", 1), (3, "Fresh produce supplier", 2),
     (4, "Beverage supplier", 3), (5, "Snacks supplier", 4), (6, "Staples supplier", 5)],
    columns=["supplier_id", "supplier_name", "lead_time_days"],
)

# category: supplier, shelf life (days), average daily units, products with selling price (Rs)
catalogue = {
    "Dairy": (1, 7, 18, {"Milk 1L": 280, "Yogurt 500g": 160, "Butter 200g": 520,
                         "Cheese slices": 450, "Cream 200ml": 190}),
    "Bakery": (2, 4, 16, {"White bread": 140, "Brown bread": 170, "Buns": 120,
                          "Rusks": 180, "Cake slices": 220}),
    "Produce": (3, 6, 20, {"Tomatoes 1kg": 150, "Potatoes 1kg": 100, "Onions 1kg": 130,
                           "Bananas dozen": 180, "Apples 1kg": 300}),
    "Beverages": (4, 270, 14, {"Cola 1.5L": 200, "Mango juice 1L": 320, "Water 1.5L": 100,
                               "Squash 800ml": 420, "Tea 450g": 850}),
    "Snacks": (5, 180, 12, {"Chips": 100, "Biscuits": 80, "Chocolate bar": 150,
                            "Nimco 250g": 260, "Noodles": 70}),
    "Staples": (6, 365, 9, {"Flour 5kg": 750, "Rice 5kg": 1700, "Sugar 1kg": 180,
                            "Cooking oil 1L": 600, "Lentils 1kg": 420}),
}
rows, base_demand = [], []
for category, (supplier_id, shelf_life, units, items) in catalogue.items():
    for name, price in items.items():
        cost = round(price * rng.uniform(0.72, 0.86), 2)
        rows.append((len(rows) + 1, name, category, supplier_id, cost, price, shelf_life))
        base_demand.append(units * rng.uniform(0.5, 1.5))
products = pd.DataFrame(rows, columns=["product_id", "product_name", "category", "supplier_id",
                                       "cost_price", "selling_price", "shelf_life_days"])

# ---------- 2. Demand assumptions ----------
weekday_effect = np.array([0.92, 0.90, 0.95, 1.00, 1.10, 1.22, 1.18])  # Monday to Sunday
# Approximate Ramadan dates: shoppers buy more food
ramadan = (((dates >= "2025-03-01") & (dates <= "2025-03-30"))
           | ((dates >= "2026-02-19") & (dates <= "2026-03-20")))


def season(category):
    summer = dates.month.isin([5, 6, 7, 8])
    effect = np.ones(len(dates))
    if category == "Beverages":
        effect[summer] = 1.35
    if category == "Dairy":
        effect[summer] = 1.10
    effect[ramadan] *= 1.25
    return effect


# ---------- 3. Day-by-day simulation ----------
lead_times = dict(zip(suppliers.supplier_id, suppliers.lead_time_days))
sales, inventory, deliveries, waste, targets = [], [], [], [], []

for s, store in enumerate(stores.itertuples()):
    for p, prod in enumerate(products.itertuples()):
        lead = lead_times[prod.supplier_id]
        usual = base_demand[p] * store_size[s]
        expected = usual * weekday_effect[dates.day_of_week] * season(prod.category)
        demand = rng.poisson(expected * rng.gamma(20, 1 / 20, len(dates)))
        # Managers differ: some order too little (stockouts), some too much (waste)
        habit = rng.uniform(0.75, 1.35)
        cover_days = min(prod.shelf_life_days * 0.6, 14)

        batches = [[int(usual * min(cover_days, 5)) + 1, len(dates) + 999]]  # [units, expiry day]
        incoming = {}  # arrival day -> units

        for d, date in enumerate(dates):
            if d in incoming:
                qty = incoming.pop(d)
                batches.append([qty, d + prod.shelf_life_days])
                deliveries.append((len(deliveries) + 1, store.store_id, prod.product_id, date,
                                   date + pd.Timedelta(days=int(prod.shelf_life_days)), qty))

            # Sell the oldest stock first
            wanted, sold = int(demand[d]), 0
            for batch in batches:
                take = min(batch[0], wanted - sold)
                batch[0] -= take
                sold += take

            # Throw away stock on its last day, plus occasional damage
            expired = sum(b[0] for b in batches if b[1] <= d + 1)
            batches = [b for b in batches if b[0] > 0 and b[1] > d + 1]
            if expired:
                waste.append((len(waste) + 1, store.store_id, prod.product_id,
                              date, expired, "Expired"))
            if batches and rng.random() < 0.004:
                damaged = min(batches[0][0], int(rng.integers(1, 5)))
                batches[0][0] -= damaged
                waste.append((len(waste) + 1, store.store_id, prod.product_id,
                              date, damaged, "Damaged"))

            stock = sum(b[0] for b in batches)
            sales.append((date, store.store_id, prod.product_id, sold, prod.selling_price))
            inventory.append((date, store.store_id, prod.product_id, stock))

            # Reorder when stock will not last until the next delivery (plus 1 day)
            if not incoming and stock < usual * (lead + 1) * habit:
                qty = int(usual * (lead + cover_days) * habit * rng.uniform(0.8, 1.2)) - stock
                if qty > 0:
                    delay = int(rng.random() < 0.08)  # 8% of deliveries are a day late
                    incoming[d + lead + delay] = qty

    # Monthly targets: planned revenue with a little management optimism
    for p, prod in enumerate(products.itertuples()):
        plan = pd.Series(base_demand[p] * store_size[s] * weekday_effect[dates.day_of_week]
                         * season(prod.category) * prod.selling_price, index=dates)
        for month, value in plan.resample("MS").sum().items():
            targets.append((month, store.store_id, prod.category, value))

sales = pd.DataFrame(sales, columns=["sale_date", "store_id", "product_id",
                                     "quantity", "unit_price"])
inventory = pd.DataFrame(inventory, columns=["stock_date", "store_id", "product_id",
                                             "closing_stock"])
deliveries = pd.DataFrame(deliveries, columns=["delivery_id", "store_id", "product_id",
                                               "delivery_date", "expiry_date", "quantity"])
waste = pd.DataFrame(waste, columns=["waste_id", "store_id", "product_id",
                                     "waste_date", "quantity", "reason"])
targets = pd.DataFrame(targets, columns=["target_month", "store_id", "category", "sales_target"])
targets = targets.groupby(["target_month", "store_id", "category"], as_index=False).sum()
targets["sales_target"] = (targets.sales_target * rng.uniform(0.95, 1.08, len(targets))).round(2)

# Parent tables come first, so foreign keys are satisfied
tables = {"stores": stores, "suppliers": suppliers, "products": products, "sales": sales,
          "inventory": inventory, "deliveries": deliveries, "waste": waste, "targets": targets}


# ---------- 4. Load into PostgreSQL ----------
def load():
    load_dotenv(ROOT / ".env")
    folder = ROOT / "data"
    folder.mkdir(exist_ok=True)

    with psycopg.connect(host="localhost", port=os.getenv("DB_PORT", "5432"),
                         dbname="retail_copilot", user="postgres",
                         password=os.environ["DB_PASSWORD"]) as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE " + ", ".join(tables))  # safe to run again
            for name, df in tables.items():
                path = folder / f"{name}.csv"
                df.to_csv(path, index=False)
                columns = ", ".join(df.columns)
                with cur.copy(f"COPY {name} ({columns}) FROM STDIN WITH (FORMAT csv, HEADER)") as copy:
                    copy.write(path.read_bytes())
                print(f"{name:<11} {len(df):>8,} rows")
    print("Done.")


if __name__ == "__main__":
    load()
