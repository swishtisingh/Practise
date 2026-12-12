"""SQLite schema and connection helpers for Expense Claim Platform."""
import os
import sqlite3
from contextlib import contextmanager


DB_PATH = os.environ.get("EXPENSE_DB", os.path.join(os.path.dirname(__file__), "expense_claims.sqlite3"))


def connect(path=None):
    con = sqlite3.connect(path or DB_PATH, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 30000")
    return con


def init_db(path=None):
    con = connect(path)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS employees(emp_code TEXT PRIMARY KEY,name TEXT NOT NULL,grade TEXT NOT NULL,role TEXT NOT NULL DEFAULT 'EMPLOYEE',manager_emp_code TEXT REFERENCES employees(emp_code),password_hash TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS categories(code TEXT PRIMARY KEY,name TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS category_limits(category TEXT NOT NULL REFERENCES categories(code),grade TEXT NOT NULL,per_item_paise INTEGER NOT NULL,monthly_cap_paise INTEGER NOT NULL,PRIMARY KEY(category,grade));
    CREATE TABLE IF NOT EXISTS fx_rates(currency TEXT NOT NULL,rate_date TEXT NOT NULL,inr_per_unit TEXT NOT NULL,PRIMARY KEY(currency,rate_date));
    CREATE TABLE IF NOT EXISTS claims(id INTEGER PRIMARY KEY AUTOINCREMENT,emp_code TEXT NOT NULL REFERENCES employees(emp_code),period TEXT NOT NULL,status TEXT NOT NULL,version INTEGER NOT NULL DEFAULT 1,claimed_paise INTEGER NOT NULL DEFAULT 0,approved_paise INTEGER NOT NULL DEFAULT 0,created_at TEXT NOT NULL,UNIQUE(emp_code,period));
    CREATE TABLE IF NOT EXISTS claim_items(id INTEGER PRIMARY KEY AUTOINCREMENT,claim_id INTEGER NOT NULL REFERENCES claims(id),category TEXT NOT NULL REFERENCES categories(code),expense_date TEXT NOT NULL,currency TEXT NOT NULL,amount TEXT NOT NULL,amount_paise INTEGER NOT NULL,converted_paise INTEGER NOT NULL,description TEXT NOT NULL,receipt_ref TEXT,receipt_path TEXT,receipt_sha256 TEXT,disallowed INTEGER NOT NULL DEFAULT 0,disallow_reason TEXT);
    CREATE TABLE IF NOT EXISTS claim_events(id INTEGER PRIMARY KEY AUTOINCREMENT,claim_id INTEGER NOT NULL REFERENCES claims(id),event_type TEXT NOT NULL,actor TEXT NOT NULL,from_status TEXT,to_status TEXT,detail TEXT,created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS payout_batches(id INTEGER PRIMARY KEY AUTOINCREMENT,period TEXT NOT NULL,created_by TEXT NOT NULL,idempotency_key TEXT NOT NULL UNIQUE,request_hash TEXT NOT NULL,total_paise INTEGER NOT NULL,response_json TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS payout_lines(id INTEGER PRIMARY KEY AUTOINCREMENT,batch_id INTEGER NOT NULL REFERENCES payout_batches(id),claim_id INTEGER NOT NULL UNIQUE REFERENCES claims(id),amount_paise INTEGER NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_claim_items_claim ON claim_items(claim_id);
    """)
    con.close()


@contextmanager
def transaction(path=None, immediate=False):
    con = connect(path)
    try:
        con.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
