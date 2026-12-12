"""Consultant utilisation, bench risk, workload outliers, and project revenue."""

from pathlib import Path

import numpy as np
import pandas as pd


WEEKS = pd.to_datetime(["2026-11-02", "2026-11-09", "2026-11-16"])


def build_report(data_dir="section_b"):
    data_dir = Path(data_dir)
    consultants = pd.read_csv(data_dir / "consultants.csv")
    allocations = pd.read_csv(data_dir / "allocations.csv")
    rates = pd.read_csv(data_dir / "project_rates.csv")

    allocations["week_start"] = pd.to_datetime(allocations["week_start"])
    allocations["billable_hours"] = pd.to_numeric(
        allocations["billable_hours"], errors="coerce"
    ).fillna(0)
    consultants["standard_hours_per_week"] = pd.to_numeric(
        consultants["standard_hours_per_week"], errors="raise"
    )

    # Reindex both axes so zero-allocation consultants and weeks remain visible.
    hours = (
        allocations.pivot_table(
            index="week_start",
            columns="emp_code",
            values="billable_hours",
            aggfunc="sum",
            fill_value=0,
        )
        .reindex(index=WEEKS, columns=consultants["emp_code"], fill_value=0)
        .fillna(0)
    )
    hours.index.name = "week_start"
    hours.columns.name = "emp_code"

    standards = consultants.set_index("emp_code")["standard_hours_per_week"]
    weekly_util = hours.divide(standards, axis="columns").mul(100).round(1)
    average_util = weekly_util.mean(axis=0).round(1)
    total_hours = hours.sum(axis=0)

    summary = consultants.set_index("emp_code")[["name", "grade"]].copy()
    summary["total_hours"] = total_hours
    summary["average_utilisation"] = average_util
    summary["bench_risk"] = summary["average_utilisation"] < 50
    summary["overloaded"] = weekly_util.gt(100).any(axis=0)
    summary = summary.reset_index()

    grade_average = (
        summary.groupby("grade", as_index=False)["average_utilisation"]
        .mean()
        .rename(columns={"average_utilisation": "average_utilisation"})
    )
    grade_average["average_utilisation"] = grade_average["average_utilisation"].round(1)

    # Join rates to source allocations and aggregate billed value by project/week.
    revenue_rows = allocations.merge(rates, on="project", how="left", validate="many_to_one")
    if revenue_rows["rate_inr_per_hour"].isna().any():
        missing = sorted(revenue_rows.loc[revenue_rows["rate_inr_per_hour"].isna(), "project"].unique())
        raise ValueError(f"Missing hourly rate(s) for project(s): {', '.join(missing)}")
    revenue_rows["revenue_inr"] = (
        revenue_rows["billable_hours"] * revenue_rows["rate_inr_per_hour"]
    )
    revenue = (
        revenue_rows.groupby(["project", "week_start"])["revenue_inr"]
        .sum()
        .reindex(
            pd.MultiIndex.from_product(
                [rates["project"].drop_duplicates(), WEEKS],
                names=["project", "week_start"],
            ),
            fill_value=0,
        )
        .rename("revenue_inr")
        .reset_index()
        .sort_values(["project", "week_start"])
    )

    # Use population standard deviation (ddof=0), with zero scores if totals are identical.
    values = total_hours.to_numpy(dtype=float)
    std = np.std(values, ddof=0)
    z_scores = np.zeros_like(values) if std == 0 else (values - np.mean(values)) / std
    outliers = pd.DataFrame({"emp_code": total_hours.index, "total_hours": values, "z_score": z_scores})
    outliers = outliers.loc[outliers["z_score"].abs() > 1].sort_values("z_score")
    outliers = outliers.merge(consultants[["emp_code", "name"]], on="emp_code", how="left")

    return {
        "weekly_hours": hours,
        "weekly_utilisation": weekly_util,
        "consultant_summary": summary,
        "grade_average_utilisation": grade_average,
        "revenue_per_project_week": revenue,
        "z_scores": pd.DataFrame(
            {"emp_code": total_hours.index, "total_hours": values, "z_score": z_scores}
        ),
        "outliers": outliers,
    }


def main():
    report = build_report()
    print("Consultant summary")
    print(
        report["consultant_summary"]
        .rename(
            columns={
                "total_hours": "total hours",
                "average_utilisation": "average utilisation (%)",
                "bench_risk": "bench risk",
                "overloaded": "overloaded",
            }
        )
        .to_string(index=False)
    )
    print("\nWeekly billable hours")
    print(report["weekly_hours"].to_string())
    print("\nWeekly utilisation (%)")
    print(report["weekly_utilisation"].to_string())
    print("\nAverage utilisation by grade (%)")
    print(report["grade_average_utilisation"].to_string(index=False))
    print("\nRevenue by project and week (INR)")
    print(report["revenue_per_project_week"].to_string(index=False))
    print("\nConsultants with |z| > 1 (population z-score)")
    print(report["outliers"].to_string(index=False))


if __name__ == "__main__":
    main()
