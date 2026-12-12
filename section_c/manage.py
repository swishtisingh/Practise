"""Administrative commands: create the bootstrap finance user and load seed JSON."""
import argparse
import json
from pathlib import Path
from decimal import Decimal

try:
    from .auth import hash_password
    from .db import connect, init_db, transaction
except ImportError:  # Also support running as `python manage.py` inside section_c/.
    from auth import hash_password
    from db import connect, init_db, transaction


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    finance = commands.add_parser("create-finance-user")
    finance.add_argument("emp_code")
    seed = commands.add_parser("seed")
    seed.add_argument("path")
    args = parser.parse_args()
    init_db()
    if args.command == "create-finance-user":
        with transaction() as con:
            con.execute("INSERT OR IGNORE INTO employees(emp_code,name,grade,role,password_hash) VALUES(?,?,?,?,?)", (args.emp_code,"Finance User","L3","FINANCE",hash_password("ChangeMe123!")))
        print(f"Finance user {args.emp_code} created. Initial password: ChangeMe123!")
        return
    data = json.loads(Path(args.path).read_text(encoding="utf-8"))
    with transaction() as con:
        for emp in data.get("employees", []):
            con.execute("INSERT OR REPLACE INTO employees(emp_code,name,grade,role,manager_emp_code,password_hash) VALUES(?,?,?,?,?,?)", (emp["emp_code"],emp["name"],emp.get("grade","L1"),emp.get("role","EMPLOYEE"),emp.get("manager_emp_code"),hash_password(emp.get("password","password"))))
        for category in data.get("categories", []):
            code=category.get("code",category.get("category")); con.execute("INSERT OR REPLACE INTO categories(code,name) VALUES(?,?)",(code,category.get("name",code)))
            for grade,limits in category.get("limits",{}).items():
                con.execute("INSERT OR REPLACE INTO category_limits(category,grade,per_item_paise,monthly_cap_paise) VALUES(?,?,?,?)",(code,grade,int(Decimal(str(limits.get("per_item_limit",limits.get("per_item",0))))*100),int(Decimal(str(limits.get("monthly_cap",0)))*100)))
        for rate in data.get("fx_rates", data.get("rates", [])):
            con.execute("INSERT OR REPLACE INTO fx_rates(currency,rate_date,inr_per_unit) VALUES(?,?,?)",(rate["currency"],rate.get("rate_date",rate.get("date")),str(rate.get("inr_per_unit",rate.get("rate")))))
    receipt_dir=Path(args.path).parent/"receipts"
    print(f"Seed loaded. Receipt directory: {receipt_dir} (files are uploaded through the API, not copied by seed).")


if __name__ == "__main__":
    main()
