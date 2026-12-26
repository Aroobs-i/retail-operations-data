"""Forecast daily demand for the next 7 days and compare it with simple guesses."""
import os
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sklearn.ensemble import HistGradientBoostingRegressor
from sqlalchemy import URL, create_engine

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
engine = create_engine(URL.create(
    "postgresql+psycopg", username="postgres", password=os.environ["DB_PASSWORD"],
    host="localhost", port=int(os.getenv("DB_PORT", "5432")), database="retail_copilot"))

sales = pd.read_sql("SELECT sale_date, store_id, product_id, quantity FROM sales", engine,
                    parse_dates=["sale_date"])
keys = ["store_id", "product_id"]

# ---------- 1. Add empty rows for the 7 days we want to predict ----------
last_day = sales.sale_date.max()
future_days = pd.DataFrame({"sale_date": pd.date_range(last_day + pd.Timedelta(days=1), periods=7)})
future = sales[keys].drop_duplicates().merge(future_days, how="cross")
df = pd.concat([sales, future]).sort_values(keys + ["sale_date"]).reset_index(drop=True)

# ---------- 2. Features: only information known at least 7 days earlier ----------
group = df.groupby(keys).quantity
for lag in (7, 14, 21, 28):
    df[f"lag_{lag}"] = group.shift(lag)
for window in (7, 28):
    df[f"avg_{window}"] = group.transform(lambda s: s.shift(7).rolling(window).mean())
df["weekday"] = df.sale_date.dt.day_of_week
df["month"] = df.sale_date.dt.month
ramadan = [("2025-03-01", "2025-03-30"), ("2026-02-19", "2026-03-20")]
df["ramadan"] = np.logical_or.reduce([df.sale_date.between(a, b) for a, b in ramadan]).astype(int)
features = keys + ["weekday", "month", "ramadan", "lag_7", "lag_14", "lag_21", "lag_28",
                   "avg_7", "avg_28"]
df = df.dropna(subset=["avg_28"])


def train(rows):
    model = HistGradientBoostingRegressor(loss="poisson", learning_rate=0.05, max_iter=300,
                                          categorical_features=keys, random_state=42)
    return model.fit(rows[features], rows.quantity)


# ---------- 3. Honest test: hide the last 8 weeks from the model ----------
cutoff = last_day - pd.Timedelta(days=56)
past = df[df.sale_date <= cutoff]
test = df[(df.sale_date > cutoff) & (df.sale_date <= last_day)]
predictions = {"Guess: same day last week": test.lag_7,
               "Guess: 28-day average": test.avg_28,
               "Machine learning model": train(past).predict(test[features])}
print("Error on 8 unseen weeks (lower is better)")
for name, predicted in predictions.items():
    error = np.abs(test.quantity - predicted)
    print(f"  {name:<28} {error.mean():.2f} units   {error.sum() / test.quantity.sum():.1%}")

# ---------- 4. Train on everything, forecast next week, save it ----------
ahead = df[df.sale_date > last_day]
model = train(df[df.sale_date <= last_day])
forecast = ahead[["sale_date"] + keys].rename(columns={"sale_date": "forecast_date"}).copy()
forecast["forecast_date"] = forecast.forecast_date.dt.date
forecast["predicted_units"] = model.predict(ahead[features]).round(1)
forecast.to_sql("forecasts", engine, if_exists="replace", index=False)
print(f"\nSaved {len(forecast):,} forecasts to the 'forecasts' table.")
