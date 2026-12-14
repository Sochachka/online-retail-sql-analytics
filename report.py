"""Reproduce the retail analysis from the UCI Excel archive."""

import hashlib
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.request import urlretrieve
from zipfile import ZipFile

import pandas as pd

ROOT = Path(__file__).resolve().parent
URL = "https://archive.ics.uci.edu/static/public/352/online+retail.zip"
ARCHIVE = ROOT / "data" / "online-retail.zip"
RESULTS = ROOT / "results"


def load_archive():
    if not ARCHIVE.exists():
        ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
        tmp = ARCHIVE.with_suffix(".download")
        urlretrieve(URL, tmp)
        with ZipFile(tmp) as archive:
            archive.getinfo("Online Retail.xlsx")
        tmp.replace(ARCHIVE)
    with ZipFile(ARCHIVE) as archive, archive.open("Online Retail.xlsx") as workbook:
        rows = pd.read_excel(workbook, dtype={"InvoiceNo": "string", "StockCode": "string"})
    rows.columns = ["invoice", "product_code", "description", "quantity",
                    "invoice_date", "unit_price", "customer_id", "country"]
    for column in ("invoice", "product_code"):
        rows[column] = rows[column].str.strip().str.upper()
    rows["customer_id"] = rows["customer_id"].astype("Int64")
    return rows


def extract(rows, database):
    results = {}
    queries = {
        "audit": "SELECT * FROM audit ORDER BY period, kind",
        "monthly_sales": "SELECT * FROM monthly_sales ORDER BY month",
        "country_sales": "SELECT * FROM country_sales ORDER BY gross_gbp DESC",
        "retention": "SELECT * FROM retention ORDER BY cohort, month_index",
        "product_credits": "SELECT * FROM product_credits ORDER BY credit_gbp DESC, product_code",
        "duplicate_sensitivity": "SELECT * FROM duplicate_sensitivity",
    }
    with closing(sqlite3.connect(database)) as conn:
        conn.create_function("regexp", 2, lambda pattern, value: bool(value and re.fullmatch(pattern, value)),
                             deterministic=True)
        rows.to_sql("invoice_lines", conn, index=False, chunksize=10000)
        # Materialize the classified rows so later queries reuse the code and sign checks.
        sql = (ROOT / "analysis.sql").read_text(encoding="utf-8")
        conn.executescript(sql)
        conn.executescript("""
            CREATE TABLE snapshot AS SELECT * FROM classified;
            DROP VIEW classified;
            CREATE VIEW classified AS SELECT * FROM snapshot;
            CREATE INDEX line_kind_month ON snapshot(kind, month);
        """)
        for name, query in queries.items():
            results[name] = pd.read_sql_query(query, conn)
    return results


def plot(monthly, retention):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    fig, (sales_ax, cohort_ax) = plt.subplots(2, 1, figsize=(11, 8), layout="constrained",
                                             gridspec_kw={"height_ratios": [1, 1.65]})
    sales_ax.bar(monthly["month"], monthly["gross_gbp"] / 1000, color="#1a716f", label="Gross merchandise sales")
    sales_ax.plot(monthly["month"], monthly["net_gbp"] / 1000, color="#dc8244", marker="o", label="After credits")
    sales_ax.set(title="Monthly merchandise sales", ylabel="GBP, thousands")
    sales_ax.set_xticks(range(len(monthly)), pd.to_datetime(monthly["month"]).dt.strftime("%b %y"))
    sales_ax.legend(frameon=False, loc="upper left")
    sales_ax.spines[["top", "right"]].set_visible(False)
    grid = retention.pivot(index="cohort", columns="month_index", values="retention_rate").drop(columns=0)
    cells = cohort_ax.imshow(grid, cmap="GnBu", vmin=0, vmax=0.65, aspect="auto")
    cohort_ax.set(title="Repeat purchases by first observed purchase month",
                  xlabel="Months since first observed purchase", ylabel="Cohort")
    cohort_ax.set_xticks(range(len(grid.columns)), grid.columns)
    cohort_ax.set_yticks(range(len(grid.index)), grid.index)
    for row, col in zip(*np.where(grid.notna().to_numpy())):
        rate = grid.iloc[row, col]
        cohort_ax.text(col, row, f"{rate:.0%}", ha="center", va="center",
                       color="white" if rate > 0.39 else "#18243a", fontsize=8)
    fig.colorbar(cells, ax=cohort_ax, format="{x:.0%}", fraction=0.025)
    fig.savefig(RESULTS / "retail-overview.png", dpi=130, facecolor="white")
    plt.close(fig)


def main():
    rows = load_archive()
    with tempfile.TemporaryDirectory() as directory:
        outputs = extract(rows, Path(directory) / "retail.sqlite")
    if outputs["audit"]["line_count"].sum() != len(rows):
        raise ValueError("Audit does not reconcile with the workbook row count.")
    monthly = outputs["monthly_sales"]
    if not (monthly["gross_gbp"] - monthly["credit_gbp"] - monthly["net_gbp"]).abs().lt(0.005).all():
        raise ValueError("Monthly sales and credits do not reconcile.")
    retention = outputs["retention"]
    if not (retention["active_buyers"] <= retention["cohort_size"]).all():
        raise ValueError("Active buyers exceed cohort size.")
    results_meta = pd.DataFrame([{
        "archive_sha256": hashlib.sha256(ARCHIVE.read_bytes()).hexdigest(),
        "input_rows": len(rows),
        "first_invoice": rows["invoice_date"].min(),
        "last_invoice": rows["invoice_date"].max(),
    }])
    RESULTS.mkdir(exist_ok=True)
    for name, data in {**outputs, "source": results_meta}.items():
        data.to_csv(RESULTS / f"{name}.csv", index=False, float_format="%.8f")
    plot(monthly, retention)


if __name__ == "__main__":
    main()
