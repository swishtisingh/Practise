"""Bugs fixed: mutable default rows persisted between calls; elapsed time used
seconds (minutes) instead of hours and mishandled overnight shifts; missing
out_time crashed instead of being skipped and counted; late employees were
duplicated and unsorted and times were compared as strings; top_n sorted in
ascending order; the required demo was missing.
"""

import csv
from datetime import datetime, timedelta


# Fix: use a fresh row list for each call instead of a shared mutable default.
def read_swipes(path, rows=None):
    if rows is None:
        rows = []
    with open(path, newline="", encoding="utf-8") as f:
        rows.extend(csv.DictReader(f))
    return rows


# Fix: calculate decimal hours, skip blank out-times, and expose their count.
def hours_per_employee(path):
    totals = {}
    skipped = 0
    for row in read_swipes(path):
        if not (row.get("out_time") or "").strip():
            skipped += 1
            continue
        start = datetime.strptime(row["in_time"].strip(), "%H:%M")
        end = datetime.strptime(row["out_time"].strip(), "%H:%M")
        if end < start:
            end += timedelta(days=1)
        worked_hours = (end - start).total_seconds() / 3600
        code = row["emp_code"]
        totals[code] = totals.get(code, 0) + worked_hours
    return {code: round(hours, 2) for code, hours in totals.items()}, skipped


# Fix: parse times and return employee codes once each in sorted order.
def late_comers(path, cutoff="09:30"):
    cutoff_time = datetime.strptime(cutoff, "%H:%M").time()
    late = {
        row["emp_code"]
        for row in read_swipes(path)
        if datetime.strptime(row["in_time"].strip(), "%H:%M").time() > cutoff_time
    }
    return sorted(late)


# Fix: return employee codes sorted by descending hours, with stable tie ordering.
def top_n(totals, n=3):
    return sorted(totals, key=lambda code: (-totals[code], code))[:max(0, n)]


# Fix: demonstrate all three functions in the required order using one CSV path.
if __name__ == "__main__":
    path = "section_b/swipes.csv"
    try:
        totals, skipped_count = hours_per_employee(path)
        print("Hours per employee:", totals, "(missing out_time rows skipped:", skipped_count, ")")
        print("Late employees:", late_comers(path))
        print("Top 3:", top_n(totals))
    except FileNotFoundError:
        print(f"Cannot run the demo: {path} was not found. Add the data kit CSV to run it.")
