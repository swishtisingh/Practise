from datetime import date

from section_c.db import connect, transaction
from section_c.services.claims import set_manager
from section_c.services.payouts import run_payout


def token(code, role="EMPLOYEE"):
    from section_c.auth import create_token
    return create_token(code, role)



def test_manager_cycle_rejected(client):
    with transaction() as con:
        try:
            set_manager(con,"ARC-2031","ARC-2040")
        except ValueError:
            pass
        else:
            assert False


def test_login_wrong_password_and_unknown_same_message(client):
    a=client.post("/auth/login",json={"emp_code":"ARC-2040","password":"x"})
    b=client.post("/auth/login",json={"emp_code":"missing","password":"x"})
    assert a.status_code==b.status_code==401
    assert a.json()["error"]["message"]==b.json()["error"]["message"]


def test_no_token_returns_401(client):
    assert client.get("/claims/1").status_code==401


def test_expired_token_returns_401(client):
    from section_c.auth import create_token
    expired=create_token("ARC-2040","EMPLOYEE",now=1)
    assert client.get("/claims/1",headers={"Authorization":"Bearer "+expired}).status_code==401


def test_claim_period_validation_and_etag(client,auth_headers):
    assert client.post("/claims",headers=auth_headers,json={"period":"2026-12"}).status_code==422
    response=client.post("/claims",headers=auth_headers,json={"period":"2026-11"})
    assert response.status_code==201 and response.headers["etag"]=='"1"'


def test_missing_and_stale_if_match(client,auth_headers):
    claim=client.post("/claims",headers=auth_headers,json={"period":"2026-11"}).json()
    item={"category":"MEALS","expense_date":"2026-11-09","currency":"USD","amount":"10","description":"meal"}
    missing=client.post(f"/claims/{claim['id']}/items",headers=auth_headers,json=item)
    assert missing.status_code==428
    stale=client.post(f"/claims/{claim['id']}/items",headers={**auth_headers,"If-Match":"\"0\""},json=item)
    assert stale.status_code==412
    assert client.get(f"/claims/{claim['id']}",headers=auth_headers).json()["version"]==1


def test_usd_uses_latest_earlier_fx_and_stale_rate_rejected(client,auth_headers):
    claim=client.post("/claims",headers=auth_headers,json={"period":"2026-11"}).json()
    hdr={**auth_headers,"If-Match":"\"1\""}
    good=client.post(f"/claims/{claim['id']}/items",headers=hdr,json={"category":"MEALS","expense_date":"2026-11-11","currency":"USD","amount":"10","description":"meal"})
    assert good.status_code==201 and good.json()["converted_paise"]==84200
    claim=client.get(f"/claims/{claim['id']}",headers=auth_headers).json()
    bad=client.post(f"/claims/{claim['id']}/items",headers={**auth_headers,"If-Match":f'"{claim["version"]}"'},json={"category":"MEALS","expense_date":"2026-11-20","currency":"USD","amount":"1","description":"meal"})
    assert bad.status_code==422


def test_per_item_grade_limit_and_monthly_cap(client,auth_headers):
    with transaction() as con:
        con.execute("UPDATE category_limits SET per_item_paise=100000,monthly_cap_paise=150000 WHERE category='MEALS' AND grade='L2'")
    claim=client.post("/claims",headers=auth_headers,json={"period":"2026-11"}).json()
    headers={**auth_headers,"If-Match":"\"1\""}
    uri=f"/claims/{claim['id']}/items"
    one=client.post(uri,headers=headers,json={"category":"MEALS","expense_date":"2026-11-09","currency":"INR","amount":"900","description":"one"})
    assert one.status_code==201
    v=client.get(f"/claims/{claim['id']}",headers=auth_headers).json()["version"]
    monthly=client.post(uri,headers={**auth_headers,"If-Match":f'"{v}"'},json={"category":"MEALS","expense_date":"2026-11-10","currency":"INR","amount":"700","description":"two"})
    assert monthly.status_code==422
    item=client.post(uri,headers={**auth_headers,"If-Match":f'"{v}"'},json={"category":"MEALS","expense_date":"2026-11-10","currency":"INR","amount":"1200","description":"too high"})
    assert item.status_code==422


def test_same_bill_passes_l3_fails_l2(client,auth_headers):
    with transaction() as con:
        con.execute("UPDATE employees SET grade='L3' WHERE emp_code='ARC-2040'")
        con.execute("UPDATE category_limits SET per_item_paise=200000,monthly_cap_paise=500000 WHERE category='MEALS' AND grade='L3'")
        con.execute("INSERT INTO employees VALUES(?,?,?,?,?,?)",("ARC-2041","L2 consultant","L2","EMPLOYEE","ARC-2031","bad$hash"))
    claim=client.post("/claims",headers=auth_headers,json={"period":"2026-11"}).json()
    payload={"category":"MEALS","expense_date":"2026-11-09","currency":"INR","amount":"1500","description":"same bill"}
    assert client.post(f"/claims/{claim['id']}/items",headers={**auth_headers,"If-Match":"\"1\""},json=payload).status_code==201
    from section_c.auth import create_token
    l2_headers={"Authorization":"Bearer "+create_token("ARC-2041","EMPLOYEE"),"If-Match":"\"1\""}
    claim2=client.post("/claims",headers=l2_headers,json={"period":"2026-11"}).json()
    assert client.post(f"/claims/{claim2['id']}/items",headers=l2_headers,json=payload).status_code==422


def test_self_and_non_manager_cannot_approve(client,auth_headers):
    with transaction() as con:
        con.execute("INSERT INTO claims(emp_code,period,status,version,claimed_paise,created_at) VALUES(?,?,'submitted',1,100000,datetime('now'))",("ARC-2040","2026-11"))
        con.execute("INSERT INTO employees VALUES(?,?,?,?,?,?)",("ARC-2042","Priya","L2","EMPLOYEE",None,"bad$hash"))
    claim_id=connect().execute("SELECT id FROM claims").fetchone()[0]
    assert client.post(f"/claims/{claim_id}/approve",headers={**auth_headers,"If-Match":"\"1\""}).status_code==403
    priya={"Authorization":"Bearer "+token("ARC-2042")}
    assert client.post(f"/claims/{claim_id}/approve",headers={**priya,"If-Match":"\"1\""}).status_code==403


def test_receipt_upload_mime_and_duplicate(client,auth_headers,tmp_path):
    claim=client.post("/claims",headers=auth_headers,json={"period":"2026-11"}).json()
    item=client.post(f"/claims/{claim['id']}/items",headers={**auth_headers,"If-Match":"\"1\""},json={"category":"MEALS","expense_date":"2026-11-09","currency":"INR","amount":"10","description":"x"}).json()
    uri=f"/claims/{claim['id']}/items/{item['id']}/receipt"
    assert client.post(uri,headers=auth_headers,files={"file":("renamed.png",b"not png","image/png")}).status_code==415
    assert client.post(uri,headers=auth_headers,files={"file":("large.png",b"\x89PNG\r\n\x1a\n"+b"x"*(2*1024*1024+1),"image/png")}).status_code==413
    png=b"\x89PNG\r\n\x1a\n"+b"x"
    assert client.post(uri,headers=auth_headers,files={"file":("receipt.png",png,"image/png")}).status_code==201
    assert client.post(uri,headers=auth_headers,files={"file":("receipt.png",png,"image/png")}).status_code==409


def test_disallow_updates_amount(client,auth_headers):
    with transaction() as con:
        cur=con.execute("INSERT INTO claims(emp_code,period,status,version,claimed_paise,created_at) VALUES(?,?,'submitted',1,20000,datetime('now'))",("ARC-2040","2026-11"))
        claim_id=cur.lastrowid
        cur=con.execute("INSERT INTO claim_items(claim_id,category,expense_date,currency,amount,amount_paise,converted_paise,description) VALUES(?,?,?,?,?,?,?,?)",(claim_id,"MEALS","2026-11-09","INR","200",20000,20000,"dinner"))
        item_id=cur.lastrowid
    manager={"Authorization":"Bearer "+token("ARC-2031")}
    response=client.post(f"/claims/{claim_id}/items/{item_id}/disallow",headers={**manager,"If-Match":"\"1\""},json={"reason":"not approved"})
    assert response.status_code==200 and response.json()["approved_amount"]=="0.00"
    assert response.json()["version"]==2


def test_manager_approval_over_limit_requires_other_finance_approver(client):
    with transaction() as con:
        con.execute("UPDATE employees SET role='FINANCE' WHERE emp_code='ARC-2031'")
        con.execute("INSERT INTO claims(emp_code,period,status,version,claimed_paise,created_at) VALUES(?,?,'submitted',1,3000000,datetime('now'))",("ARC-2040","2026-11"))
        con.execute("INSERT INTO claim_items(claim_id,category,expense_date,currency,amount,amount_paise,converted_paise,description) VALUES(1,'MEALS','2026-11-09','INR','30000',3000000,3000000,'x')")
    manager={"Authorization":"Bearer "+token("ARC-2031")}
    response=client.post("/claims/1/approve",headers={**manager,"If-Match":"\"1\""})
    assert response.status_code==200 and response.json()["status"]=="manager_approved"
    # The same person who manager-approved cannot give the second approval.
    finance={"Authorization":"Bearer "+token("ARC-2031","FINANCE")}
    response=client.post("/claims/1/approve",headers={**finance,"If-Match":"\"2\""})
    assert response.status_code==403


def test_payout_key_replay_and_conflict(client):
    # Seed a single approved claim for the atomic payout path.
    with transaction() as con:
        cur=con.execute("INSERT INTO claims(emp_code,period,status,version,approved_paise,created_at) VALUES(?,?,'approved',1,2704900,datetime('now'))",("ARC-2040","2026-11"))
    path=connect().execute("PRAGMA database_list").fetchone()[2]
    first,created=run_payout(path,"2026-11","ARC-3001","same-key")
    replay,replayed_created=run_payout(path,"2026-11","ARC-3001","same-key")
    assert created and not replayed_created and replay==first and first["line_count"]==1
    try: run_payout(path,"2026-10","ARC-3001","same-key")
    except FileExistsError: pass
    else: assert False


def test_payout_line_failure_rolls_back(monkeypatch,client):
    import section_c.services.payouts as payouts
    with transaction() as con:
        con.execute("INSERT INTO claims(emp_code,period,status,version,approved_paise,created_at) VALUES(?,?,'approved',1,100,datetime('now'))",("ARC-2040","2026-11"))
    path=connect().execute("PRAGMA database_list").fetchone()[2]
    original=payouts.transaction
    class Broken:
        def __enter__(self):
            self.ctx=original(path,immediate=True); self.con=self.ctx.__enter__(); self.con.execute("CREATE TRIGGER fail_line BEFORE INSERT ON payout_lines BEGIN SELECT RAISE(ABORT,'forced'); END"); return self.con
        def __exit__(self,*args): return self.ctx.__exit__(*args)
    monkeypatch.setattr(payouts,"transaction",lambda *a,**k: Broken())
    try: payouts.run_payout(path,"2026-11","ARC-3001","rollback-key")
    except Exception: pass
    check=connect(path)
    assert check.execute("SELECT status FROM claims").fetchone()[0]=="approved"
    assert check.execute("SELECT COUNT(*) FROM payout_batches").fetchone()[0]==0
