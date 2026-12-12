import os
import pytest

from section_c import db
from section_c import app as app_module


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_file = str(tmp_path / "test.sqlite3")
    uploads = tmp_path / "uploads"
    monkeypatch.setenv("JWT_SECRET", "pytest-secret-key")
    monkeypatch.setenv("EXPENSE_DB", db_file)
    db.DB_PATH = db_file
    app_module.DB_PATH = db_file
    app_module.UPLOAD_DIR = uploads
    db.init_db(db_file)
    with db.transaction(db_file) as con:
        con.execute("INSERT INTO employees VALUES(?,?,?,?,?,?)", ("ARC-3001","Meera","L3","FINANCE",None,"bad$hash"))
        con.execute("INSERT INTO employees VALUES(?,?,?,?,?,?)", ("ARC-2031","Vikram","L3","EMPLOYEE",None,"bad$hash"))
        con.execute("INSERT INTO employees VALUES(?,?,?,?,?,?)", ("ARC-2040","Rohan","L2","EMPLOYEE","ARC-2031","bad$hash"))
        con.execute("INSERT INTO categories VALUES(?,?)", ("MEALS","Meals"))
        for grade in ("L1","L2","L3"):
            con.execute("INSERT INTO category_limits VALUES(?,?,?,?)", ("MEALS",grade,1000000,3000000))
        con.execute("INSERT INTO fx_rates VALUES(?,?,?)", ("USD","2026-11-09","84.2"))
    from fastapi.testclient import TestClient
    with TestClient(app_module.app) as test_client:
        yield test_client


def token(client, code, role="EMPLOYEE"):
    from section_c.auth import create_token
    return create_token(code, role)


@pytest.fixture
def auth_headers(client):
    return {"Authorization": "Bearer " + token(client,"ARC-2040")}
