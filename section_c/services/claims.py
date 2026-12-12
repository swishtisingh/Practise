"""Claim rules kept out of route handlers."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from ..db import transaction

TODAY = date(2026, 11, 20)


def money_paise(value):
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def add_item(db_path, claim_id, actor, data):
    with transaction(db_path, immediate=True) as con:
        claim = con.execute("SELECT * FROM claims WHERE id=?", (claim_id,)).fetchone()
        if not claim:
            raise LookupError("CLAIM_NOT_FOUND")
        if claim["emp_code"] != actor:
            raise PermissionError("FORBIDDEN")
        if claim["status"] != "draft":
            raise ValueError("ILLEGAL_STATE")
        expense_date = date.fromisoformat(data["expense_date"])
        if expense_date.strftime("%Y-%m") != claim["period"]:
            raise ValueError("VALIDATION_ERROR")
        if expense_date > TODAY:
            raise ValueError("VALIDATION_ERROR")
        employee = con.execute("SELECT grade FROM employees WHERE emp_code=?", (actor,)).fetchone()
        limit = con.execute("SELECT * FROM category_limits WHERE category=? AND grade=?", (data["category"], employee["grade"])).fetchone()
        if not limit:
            raise ValueError("VALIDATION_ERROR")
        amount = Decimal(str(data["amount"]))
        if amount <= 0:
            raise ValueError("VALIDATION_ERROR")
        if data["currency"] == "INR":
            rate = Decimal(1)
        else:
            fx = con.execute("SELECT rate_date,inr_per_unit FROM fx_rates WHERE currency=? AND rate_date<=? ORDER BY rate_date DESC LIMIT 1", (data["currency"], expense_date.isoformat())).fetchone()
            if not fx or (expense_date - date.fromisoformat(fx["rate_date"])).days > 7:
                raise ValueError("FX_RATE_UNAVAILABLE")
            rate = Decimal(fx["inr_per_unit"])
        converted = amount * rate
        paise = money_paise(converted)
        if paise > limit["per_item_paise"]:
            raise ValueError("ITEM_LIMIT_EXCEEDED")
        used = con.execute("SELECT COALESCE(SUM(converted_paise),0) FROM claim_items WHERE claim_id=? AND category=? AND disallowed=0", (claim_id, data["category"])).fetchone()[0]
        if used + paise > limit["monthly_cap_paise"]:
            raise ValueError("MONTHLY_CAP_EXCEEDED")
        cur = con.execute("INSERT INTO claim_items(claim_id,category,expense_date,currency,amount,amount_paise,converted_paise,description,receipt_ref) VALUES(?,?,?,?,?,?,?,?,?)", (claim_id,data["category"],expense_date.isoformat(),data["currency"],str(amount),money_paise(amount),paise,data["description"],data.get("receipt_ref")))
        con.execute("UPDATE claims SET claimed_paise=claimed_paise+?,version=version+1 WHERE id=?", (paise,claim_id))
        con.execute("INSERT INTO claim_events(claim_id,event_type,actor,detail,created_at) VALUES(?,?,?,?,datetime('now'))", (claim_id,"item_added",actor,str(cur.lastrowid)))
        return dict(con.execute("SELECT * FROM claim_items WHERE id=?", (cur.lastrowid,)).fetchone())


def assert_version(claim, if_match):
    if if_match is None:
        from fastapi import HTTPException
        raise HTTPException(428, detail={"code":"IF_MATCH_REQUIRED","message":"If-Match header required"})
    if if_match.strip('"') != str(claim["version"]):
        from fastapi import HTTPException
        raise HTTPException(412, detail={"code":"STALE_VERSION","message":"Claim has changed"})


def set_manager(con, employee_code, manager_code):
    if employee_code == manager_code:
        raise ValueError("VALIDATION_ERROR")
    cursor = manager_code
    seen = {employee_code}
    while cursor:
        if cursor in seen:
            raise ValueError("VALIDATION_ERROR")
        seen.add(cursor)
        row = con.execute("SELECT manager_emp_code FROM employees WHERE emp_code=?", (cursor,)).fetchone()
        if not row:
            break
        cursor = row[0]
    con.execute("UPDATE employees SET manager_emp_code=? WHERE emp_code=?", (manager_code,employee_code))
