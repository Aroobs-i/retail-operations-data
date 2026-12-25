"""Check the data, then write an Excel reorder report for store managers."""
import os
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import URL, create_engine

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
engine = create_engine(URL.create(
    "postgresql+psycopg", username="postgres", password=os.environ["DB_PASSWORD"],
    host="localhost", port=int(os.getenv("DB_PORT", "5432")), database="retail_copilot"))

tables = ["stores", "suppliers", "products", "sales", "inventory"]
data = {name: pd.read_sql(f"SELECT * FROM {name}", engine) for name in tables}
sales, inventory = data["sales"], data["inventory"]
keys = ["store_id", "product_id"]

# ---------- 1. Data quality checks ----------
expected_rows = inventory.stock_date.nunique() * len(data["stores"]) * len(data["products"])
checks = {
    "Missing values": sum(int(df.isna().sum().sum()) for df in data.values()),
    "Duplicate sales rows": int(sales.duplicated(["sale_date"] + keys).sum()),
    "Negative sales": int((sales.quantity < 0).sum()),
    "Negative stock": int((inventory.closing_stock < 0).sum()),
    "Missing inventory rows": expected_rows - len(inventory),
}
checks = pd.DataFrame({"Check": checks.keys(), "Problems found": checks.values()})
print(checks.to_string(index=False))
if checks["Problems found"].any():
    raise SystemExit("Fix the data before trusting the report.")

# ---------- 2. Reorder logic (same rules as the Power BI action page) ----------
latest = inventory.stock_date.max()
recent = sales[pd.to_datetime(sales.sale_date) > pd.to_datetime(latest) - pd.Timedelta(days=28)]
avg_sales = (recent.groupby(keys).quantity.sum() / 28).rename("avg_daily_sales")

report = (inventory[inventory.stock_date == latest][keys + ["closing_stock"]]
          .join(avg_sales, on=keys)
          .merge(data["stores"], on="store_id")
          .merge(data["products"], on="product_id")
          .merge(data["suppliers"], on="supplier_id"))
report["days_of_cover"] = report.closing_stock / report.avg_daily_sales
report = report[report.days_of_cover <= report.lead_time_days].copy()

# Order enough for the delivery wait plus up to a week (less for short shelf life)
extra_days = np.minimum(7, report.shelf_life_days // 2)
needed = report.avg_daily_sales * (report.lead_time_days + extra_days) - report.closing_stock
report["order_qty"] = np.ceil(needed).astype(int)
report["order_cost"] = report.order_qty * report.cost_price.astype(float)

report = report.sort_values(["store_name", "days_of_cover"])
columns = {"store_name": "Store", "product_name": "Product", "supplier_name": "Supplier",
           "closing_stock": "Current Stock", "avg_daily_sales": "Avg Daily Sales",
           "days_of_cover": "Days of Cover", "lead_time_days": "Lead Time",
           "order_qty": "Suggested Order", "order_cost": "Order Cost (Rs)"}
report = report[list(columns)].rename(columns=columns).round(2)
summary = (report.groupby("Store", as_index=False)
           .agg(**{"Items to Reorder": ("Product", "count"),
                   "Order Cost (Rs)": ("Order Cost (Rs)", "sum")})
           .sort_values("Order Cost (Rs)", ascending=False))

# ---------- 3. Write and format the Excel file ----------
path = ROOT / "data" / f"reorder_report_{latest}.xlsx"
path.parent.mkdir(exist_ok=True)
with pd.ExcelWriter(path, engine="openpyxl") as writer:
    summary.to_excel(writer, sheet_name="Summary", index=False)
    report.to_excel(writer, sheet_name="Reorder List", index=False)
    checks.to_excel(writer, sheet_name="Data Checks", index=False)
    for sheet in writer.sheets.values():
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for column in sheet.columns:
            header = column[0]
            header.font = Font(bold=True, color="FFFFFF")
            header.fill = PatternFill("solid", fgColor="1F3D2F")
            header.alignment = Alignment(horizontal="center")
            width = max(len(str(cell.value)) for cell in column) + 4
            sheet.column_dimensions[header.column_letter].width = width
            if header.value == "Order Cost (Rs)":
                for cell in column[1:]:
                    cell.number_format = "#,##0"

print(f"\n{len(report)} items to reorder. Saved: {path}")
