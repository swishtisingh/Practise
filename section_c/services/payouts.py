"""Atomic payout batches with idempotency."""
import hashlib
import json

from ..db import transaction


def run_payout(db_path, period, actor, key):
    body_hash = hashlib.sha256(json.dumps({"period": period}, sort_keys=True).encode()).hexdigest()
    with transaction(db_path, immediate=True) as con:
        prior = con.execute("SELECT * FROM payout_batches WHERE idempotency_key=?", (key,)).fetchone()
        if prior:
            if prior["request_hash"] != body_hash:
                raise FileExistsError("IDEMPOTENCY_CONFLICT")
            return json.loads(prior["response_json"]), False
        claims = con.execute("SELECT * FROM claims WHERE period=? AND status='approved' ORDER BY id", (period,)).fetchall()
        if not claims:
            raise ValueError("NO_APPROVED_CLAIMS")
        total = sum(row["approved_paise"] for row in claims)
        cur = con.execute("INSERT INTO payout_batches(period,created_by,idempotency_key,request_hash,total_paise,response_json) VALUES(?,?,?,?,?,?)", (period,actor,key,body_hash,total,"{}"))
        batch_id = cur.lastrowid
        for claim in claims:
            con.execute("INSERT INTO payout_lines(batch_id,claim_id,amount_paise) VALUES(?,?,?)", (batch_id,claim["id"],claim["approved_paise"]))
            con.execute("UPDATE claims SET status='paid',version=version+1 WHERE id=?", (claim["id"],))
            con.execute("INSERT INTO claim_events(claim_id,event_type,actor,from_status,to_status,detail,created_at) VALUES(?,?,?,?,?,?,datetime('now'))", (claim["id"],"paid",actor,"approved","paid",str(batch_id)))
        response = {"id": batch_id, "period": period, "line_count": len(claims), "total_amount": f"{total/100:.2f}"}
        con.execute("UPDATE payout_batches SET response_json=? WHERE id=?", (json.dumps(response),batch_id))
        return response, True
