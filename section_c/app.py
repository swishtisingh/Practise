"""FastAPI application for the Expense Claim Platform."""
import hashlib
import json
import logging
import os
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse

from .auth import create_token, decode_token, verify_password
from .db import DB_PATH, connect, init_db, transaction
from .schemas import CategoryRequest, ClaimRequest, DisallowRequest, EmployeeRequest, FxRequest, ItemRequest, LoginRequest, PayoutRequest
from .services.claims import add_item, assert_version, money_paise, set_manager
from .services.payouts import run_payout

TODAY = date(2026, 11, 20)
UPLOAD_DIR = Path(os.environ.get("EXPENSE_UPLOAD_DIR", Path(__file__).parent / "uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("expense_claims")
app = FastAPI(title="Expense Claim Platform")


@app.on_event("startup")
def startup():
    init_db()


def error(status, code, message):
    raise HTTPException(status_code=status, detail={"code": code, "message": message})


@app.exception_handler(HTTPException)
async def logged_http_error(request, exc):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "HTTP_ERROR", "message": str(exc.detail)}
    logger.warning("http_error status=%s code=%s claim_id=%s emp_code=%s", exc.status_code, detail.get("code"), request.path_params.get("claim_id", "-"), getattr(request.state, "emp_code", "-"))
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=exc.status_code, content={"error": detail})


@app.exception_handler(Exception)
async def logged_server_error(request, exc):
    logger.exception("server_error claim_id=%s emp_code=%s", request.path_params.get("claim_id", "-"), getattr(request.state, "emp_code", "-"))
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=500, content={"error": {"code": "INTERNAL_ERROR", "message": "Internal server error"}})


@app.exception_handler(RequestValidationError)
async def logged_validation_error(request, exc):
    logger.warning("http_error status=422 code=VALIDATION_ERROR claim_id=%s emp_code=%s", request.path_params.get("claim_id", "-"), "-")
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=422, content={"error": {"code": "VALIDATION_ERROR", "message": "Request validation failed"}})


def current_user(authorization: str | None = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        error(401, "UNAUTHORIZED", "Invalid credentials")
    try:
        return decode_token(authorization[7:])
    except ValueError:
        error(401, "UNAUTHORIZED", "Invalid credentials")


def finance(user=Depends(current_user)):
    if user.get("role") != "FINANCE":
        error(403, "FORBIDDEN", "Finance role required")
    return user


def _claim(con, claim_id):
    row = con.execute("SELECT * FROM claims WHERE id=?", (claim_id,)).fetchone()
    if not row:
        error(404, "CLAIM_NOT_FOUND", "Claim not found")
    return row


def _claim_view(con, claim_id):
    claim = dict(_claim(con, claim_id))
    claim["claimed_amount"] = f"{claim.pop('claimed_paise') / 100:.2f}"
    claim["approved_amount"] = f"{claim.pop('approved_paise') / 100:.2f}"
    claim["items"] = [dict(r) for r in con.execute("SELECT * FROM claim_items WHERE claim_id=? ORDER BY id", (claim_id,))]
    return claim


@app.post("/auth/login")
def login(data: LoginRequest):
    con = connect()
    row = con.execute("SELECT * FROM employees WHERE emp_code=?", (data.emp_code,)).fetchone()
    con.close()
    if not row or not verify_password(data.password, row["password_hash"]):
        error(401, "UNAUTHORIZED", "Invalid emp_code or password")
    return {"access_token": create_token(row["emp_code"], row["role"]), "token_type": "bearer"}


@app.post("/employees", status_code=201)
def create_employee(data: EmployeeRequest, user=Depends(finance)):
    with transaction() as con:
        try:
            con.execute("INSERT INTO employees(emp_code,name,grade,role,manager_emp_code,password_hash) VALUES(?,?,?,?,?,?)", (data.emp_code,data.name,data.grade,data.role,data.manager_emp_code,__import__('section_c.auth',fromlist=['hash_password']).hash_password(data.password)))
        except Exception as exc:
            error(422, "VALIDATION_ERROR", "Employee could not be created")
    return {"emp_code": data.emp_code, "name": data.name, "grade": data.grade, "role": data.role, "manager_emp_code": data.manager_emp_code}


@app.put("/employees/{emp_code}/manager")
def update_manager(emp_code: str, body: dict, user=Depends(finance)):
    try:
        with transaction() as con:
            set_manager(con, emp_code, body.get("manager_emp_code"))
    except ValueError:
        error(422, "VALIDATION_ERROR", "Manager assignment creates a reporting cycle")
    return {"emp_code": emp_code, "manager_emp_code": body.get("manager_emp_code")}


@app.post("/categories", status_code=201)
def create_category(data: CategoryRequest, user=Depends(finance)):
    with transaction() as con:
        con.execute("INSERT INTO categories(code,name) VALUES(?,?)", (data.code,data.name))
        for grade, limits in data.limits.items():
            con.execute("INSERT INTO category_limits(category,grade,per_item_paise,monthly_cap_paise) VALUES(?,?,?,?)", (data.code,grade,money_paise(limits["per_item_limit"]),money_paise(limits["monthly_cap"])))
    return {"code": data.code, "name": data.name, "limits": data.limits}


@app.post("/fx-rates", status_code=201)
def create_fx(data: FxRequest, user=Depends(finance)):
    with transaction() as con:
        con.execute("INSERT INTO fx_rates(currency,rate_date,inr_per_unit) VALUES(?,?,?)", (data.currency,data.rate_date,str(Decimal(data.inr_per_unit))))
        rowid = con.execute("SELECT rowid FROM fx_rates WHERE currency=? AND rate_date=?", (data.currency,data.rate_date)).fetchone()[0]
    return {"id": rowid, **data.model_dump()}


@app.post("/claims", status_code=201)
def create_claim(data: ClaimRequest, user=Depends(current_user)):
    try:
        date.fromisoformat(data.period + "-01")
    except ValueError:
        error(422, "VALIDATION_ERROR", "Period must use YYYY-MM")
    if data.period != "2026-11":
        error(422, "VALIDATION_ERROR", "Claims are only open for 2026-11")
    with transaction() as con:
        cur = con.execute("INSERT INTO claims(emp_code,period,status,created_at) VALUES(?,?,'draft',datetime('now'))", (user["sub"],data.period))
        claim_id = cur.lastrowid
        con.execute("INSERT INTO claim_events(claim_id,event_type,actor,to_status,created_at) VALUES(?,?,?,?,datetime('now'))", (claim_id,"created",user["sub"],"draft"))
    con = connect(); view = _claim_view(con, claim_id); con.close()
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=201, content=view, headers={"ETag": '"1"'})


@app.get("/claims/{claim_id}")
def get_claim(claim_id: int, user=Depends(current_user)):
    con = connect(); claim = _claim(con, claim_id)
    manager = con.execute("SELECT manager_emp_code FROM employees WHERE emp_code=?", (claim["emp_code"],)).fetchone()
    is_manager = bool(manager and manager[0] == user["sub"])
    if claim["emp_code"] != user["sub"] and user["role"] != "FINANCE" and not is_manager:
        con.close(); error(403, "FORBIDDEN", "You cannot view this claim")
    view = _claim_view(con, claim_id); con.close()
    from fastapi.responses import JSONResponse
    return JSONResponse(view, headers={"ETag": f'"{view["version"]}"'})


@app.post("/claims/{claim_id}/items", status_code=201)
def add_claim_item(claim_id: int, data: ItemRequest, if_match: str | None = Header(default=None, alias="If-Match"), user=Depends(current_user)):
    con = connect(); claim = _claim(con, claim_id); con.close()
    assert_version(claim, if_match)
    try:
        item = add_item(DB_PATH, claim_id, user["sub"], data.model_dump())
    except LookupError:
        error(404, "CLAIM_NOT_FOUND", "Claim not found")
    except PermissionError:
        error(403, "FORBIDDEN", "You cannot edit this claim")
    except ValueError as exc:
        if str(exc) == "ILLEGAL_STATE": error(409,"ILLEGAL_STATE","Only draft claims can be edited")
        codes = {"FX_RATE_UNAVAILABLE": (422,"FX_RATE_UNAVAILABLE","No recent FX rate"),"ITEM_LIMIT_EXCEEDED":(422,"ITEM_LIMIT_EXCEEDED","Per-item limit exceeded"),"MONTHLY_CAP_EXCEEDED":(422,"MONTHLY_CAP_EXCEEDED","Monthly category cap exceeded")}
        status, code, message = codes.get(str(exc), (422,"VALIDATION_ERROR","Invalid claim item")); error(status,code,message)
    con = connect(); version = _claim(con, claim_id)["version"]; con.close()
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=201, content=item, headers={"ETag": f'"{version}"'})


@app.post("/claims/{claim_id}/items/{item_id}/receipt", status_code=201)
async def upload_receipt(claim_id: int, item_id: int, file: UploadFile = File(...), user=Depends(current_user)):
    payload = await file.read(2 * 1024 * 1024 + 1)
    if len(payload) > 2 * 1024 * 1024:
        error(413,"FILE_TOO_LARGE","Receipt must not exceed 2 MB")
    extension = Path(file.filename or "").suffix.lower()
    allowed = {".pdf": b"%PDF-", ".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff"}
    if extension not in allowed or not payload.startswith(allowed[extension]):
        error(415,"UNSUPPORTED_MEDIA_TYPE","Receipt must be a valid PDF, PNG or JPEG")
    digest = hashlib.sha256(payload).hexdigest()
    con = connect(); claim = _claim(con, claim_id)
    if claim["emp_code"] != user["sub"]:
        con.close(); error(403,"FORBIDDEN","You cannot upload to this claim")
    item = con.execute("SELECT * FROM claim_items WHERE id=? AND claim_id=?", (item_id,claim_id)).fetchone()
    if not item:
        con.close(); error(404,"ITEM_NOT_FOUND","Claim item not found")
    if con.execute("SELECT 1 FROM claim_items WHERE receipt_sha256=?", (digest,)).fetchone():
        con.close(); error(409,"DUPLICATE_RECEIPT","This receipt has already been used")
    con.close()
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{claim_id}_{item_id}_{digest}{extension}"; path = UPLOAD_DIR / name
    path.write_bytes(payload)
    with transaction() as con:
        con.execute("UPDATE claim_items SET receipt_path=?,receipt_sha256=? WHERE id=?", (str(path),digest,item_id))
    return {"item_id":item_id,"filename":name}


@app.get("/claims/{claim_id}/items/{item_id}/receipt")
def download_receipt(claim_id: int, item_id: int, user=Depends(current_user)):
    con = connect(); claim = _claim(con, claim_id); item = con.execute("SELECT receipt_path FROM claim_items WHERE id=? AND claim_id=?", (item_id,claim_id)).fetchone(); con.close()
    if claim["emp_code"] != user["sub"] and user["role"] != "FINANCE": error(403,"FORBIDDEN","Forbidden")
    if not item or not item[0]: error(404,"RECEIPT_NOT_FOUND","Receipt not found")
    return FileResponse(item[0])


@app.post("/claims/{claim_id}/submit")
def submit_claim(claim_id: int, if_match: str | None = Header(default=None, alias="If-Match"), user=Depends(current_user)):
    return transition(claim_id,"submitted",user,if_match)


@app.post("/claims/{claim_id}/approve")
def approve_claim(claim_id: int, if_match: str | None = Header(default=None, alias="If-Match"), user=Depends(current_user)):
    con=connect(); claim=_claim(con,claim_id); con.close()
    target = "manager_approved" if claim["status"] == "submitted" else "approved"
    return transition(claim_id,target,user,if_match)


@app.post("/claims/{claim_id}/reject")
def reject_claim(claim_id: int, if_match: str | None = Header(default=None, alias="If-Match"), user=Depends(current_user)):
    return transition(claim_id,"rejected",user,if_match)


def transition(claim_id, target, user, if_match):
    with transaction() as con:
        claim = _claim(con, claim_id); assert_version(claim,if_match)
        if target == "submitted":
            if claim["emp_code"] != user["sub"]: error(403,"FORBIDDEN","Only the claimant may submit")
            if claim["status"] != "draft": error(409,"ILLEGAL_STATE","Claim is not a draft")
            missing = con.execute("SELECT COUNT(*) FROM claim_items WHERE claim_id=? AND receipt_path IS NULL AND disallowed=0", (claim_id,)).fetchone()[0]
            if missing: error(422,"VALIDATION_ERROR","Every claim item needs a receipt")
            new_status="submitted"; amount=claim["claimed_paise"]
        elif target in ("manager_approved","rejected"):
            employee = con.execute("SELECT manager_emp_code FROM employees WHERE emp_code=?", (claim["emp_code"],)).fetchone()
            if user["sub"] == claim["emp_code"] or not employee or employee[0] != user["sub"]: error(403,"FORBIDDEN","Only the direct manager may review")
            if claim["status"] != "submitted": error(409,"ILLEGAL_STATE","Claim is not submitted")
            amount=claim["approved_paise"] if target=="rejected" else sum(r[0] for r in con.execute("SELECT converted_paise FROM claim_items WHERE claim_id=? AND disallowed=0",(claim_id,)))
            new_status=target
            if target == "manager_approved" and amount <= 2_500_000:
                new_status = "approved"
        else:
            if user["role"] != "FINANCE": error(403,"FORBIDDEN","Finance role required")
            if claim["status"] != "manager_approved": error(409,"ILLEGAL_STATE","Claim is not manager approved")
            prior=con.execute("SELECT actor FROM claim_events WHERE claim_id=? AND event_type='manager_approved' ORDER BY id DESC LIMIT 1",(claim_id,)).fetchone()
            if prior and prior[0] == user["sub"]: error(403,"FORBIDDEN","A different finance approver is required")
            employee=con.execute("SELECT manager_emp_code FROM employees WHERE emp_code=?",(claim["emp_code"],)).fetchone()
            if employee and employee[0]==user["sub"]: error(403,"FORBIDDEN","Manager cannot give finance approval")
            new_status="approved"; amount=claim["approved_paise"]
        con.execute("UPDATE claims SET status=?,approved_paise=?,version=version+1 WHERE id=?",(new_status,amount,claim_id))
        con.execute("INSERT INTO claim_events(claim_id,event_type,actor,from_status,to_status,created_at) VALUES(?,?,?,?,?,datetime('now'))",(claim_id,"manager_approved" if target=="manager_approved" else target,user["sub"],claim["status"],new_status))
        updated=_claim(con,claim_id)
    from fastapi.responses import JSONResponse
    return JSONResponse({"id":claim_id,"status":updated["status"],"approved_amount":f"{updated['approved_paise']/100:.2f}","version":updated["version"]},headers={"ETag":f'"{updated["version"]}"'})


@app.post("/claims/{claim_id}/items/{item_id}/disallow")
def disallow_item(claim_id: int,item_id: int,data: DisallowRequest,if_match: str | None=Header(default=None,alias="If-Match"),user=Depends(current_user)):
    with transaction() as con:
        claim=_claim(con,claim_id); assert_version(claim,if_match)
        employee=con.execute("SELECT manager_emp_code FROM employees WHERE emp_code=?",(claim["emp_code"],)).fetchone()
        if not employee or employee[0]!=user["sub"]: error(403,"FORBIDDEN","Only the direct manager may disallow items")
        if claim["status"]!="submitted": error(409,"ILLEGAL_STATE","Claim is not submitted")
        item=con.execute("SELECT * FROM claim_items WHERE id=? AND claim_id=?",(item_id,claim_id)).fetchone()
        if not item: error(404,"ITEM_NOT_FOUND","Claim item not found")
        con.execute("UPDATE claim_items SET disallowed=1,disallow_reason=? WHERE id=?",(data.reason,item_id))
        amount=sum(r[0] for r in con.execute("SELECT converted_paise FROM claim_items WHERE claim_id=? AND disallowed=0",(claim_id,)))
        con.execute("UPDATE claims SET claimed_paise=claimed_paise-?,approved_paise=?,version=version+1 WHERE id=?",(item["converted_paise"],amount,claim_id))
        con.execute("INSERT INTO claim_events(claim_id,event_type,actor,from_status,to_status,detail,created_at) VALUES(?,?,?,?,?,?,datetime('now'))",(claim_id,"item_disallowed",user["sub"],claim["status"],claim["status"],data.reason))
        updated=_claim(con,claim_id)
    from fastapi.responses import JSONResponse
    return JSONResponse({"id":claim_id,"status":updated["status"],"approved_amount":f"{updated['approved_paise']/100:.2f}","version":updated["version"]},headers={"ETag":f'"{updated["version"]}"'})


@app.get("/manager/claims")
def manager_queue(user=Depends(current_user)):
    con=connect(); rows=con.execute("SELECT c.id,c.emp_code,c.period,c.status,c.version FROM claims c JOIN employees e ON e.emp_code=c.emp_code WHERE e.manager_emp_code=? AND c.status='submitted' ORDER BY c.id",(user["sub"],)).fetchall(); con.close(); return [dict(r) for r in rows]


@app.get("/claims/{claim_id}/events")
def claim_events(claim_id:int,user=Depends(current_user)):
    con=connect(); claim=_claim(con,claim_id)
    if claim["emp_code"]!=user["sub"] and user["role"]!="FINANCE": con.close(); error(403,"FORBIDDEN","Forbidden")
    rows=con.execute("SELECT event_type,actor AS emp_code,from_status,to_status,detail,created_at FROM claim_events WHERE claim_id=? ORDER BY id",(claim_id,)).fetchall(); con.close(); return [dict(r) for r in rows]


@app.post("/payouts",status_code=201)
def payout(data:PayoutRequest,idempotency_key:str=Header(alias="Idempotency-Key"),user=Depends(finance)):
    try: result,created=run_payout(DB_PATH,data.period,user["sub"],idempotency_key)
    except FileExistsError: error(409,"IDEMPOTENCY_CONFLICT","Idempotency key used with a different request")
    except ValueError: error(422,"NO_APPROVED_CLAIMS","No approved claims for this period")
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=201,content=result)


@app.get("/payouts/{batch_id}")
def get_payout(batch_id:int,user=Depends(finance)):
    con=connect(); row=con.execute("SELECT * FROM payout_batches WHERE id=?",(batch_id,)).fetchone()
    if not row: con.close(); error(404,"PAYOUT_NOT_FOUND","Payout batch not found")
    result=json.loads(row["response_json"]); result["lines"]=[dict(r) for r in con.execute("SELECT claim_id,amount_paise FROM payout_lines WHERE batch_id=?",(batch_id,))]; con.close(); return result
