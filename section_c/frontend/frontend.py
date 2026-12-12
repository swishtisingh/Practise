"""Small browser UI for login, claim access, item entry, receipts and review."""
import requests
import streamlit as st

st.set_page_config(page_title="Expense Claim Platform", page_icon="🧾")
st.title("Expense Claim Platform")
base = st.sidebar.text_input("API URL", "http://127.0.0.1:8000")
if "token" not in st.session_state:
    st.session_state.token = ""
if "claim" not in st.session_state:
    st.session_state.claim = None


def call(method, path, **kwargs):
    headers = kwargs.pop("headers", {})
    if st.session_state.token:
        headers["Authorization"] = "Bearer " + st.session_state.token
    response = requests.request(method, base + path, headers=headers, **kwargs)
    if response.status_code == 401:
        st.session_state.token = ""
        st.session_state.claim = None
        st.error("Session expired or login required. Please log in again.")
        st.rerun()
    if response.status_code == 412 and st.session_state.claim:
        refresh = requests.get(base + f"/claims/{st.session_state.claim['id']}", headers={"Authorization": "Bearer " + st.session_state.token})
        if refresh.ok:
            st.session_state.claim = refresh.json()
    return response


with st.sidebar:
    if not st.session_state.token:
        with st.form("login"):
            emp_code = st.text_input("Employee code")
            password = st.text_input("Password", type="password")
            if st.form_submit_button("Log in"):
                response = requests.post(base + "/auth/login", json={"emp_code": emp_code, "password": password})
                if response.ok:
                    st.session_state.token = response.json()["access_token"]
                    st.success("Logged in")
                else:
                    st.error(response.json().get("error", {}).get("message", "Login failed"))
    else:
        st.caption("Signed in")
        if st.button("Log out"):
            st.session_state.token = ""
            st.session_state.claim = None
            st.rerun()

if st.session_state.token:
    with st.form("open_claim"):
        period = st.text_input("Claim period", "2026-11")
        if st.form_submit_button("Open claim"):
            response = call("POST", "/claims", json={"period": period})
            if response.ok:
                st.session_state.claim = response.json()
            else:
                st.error(response.json().get("error", {}).get("message", "Request failed"))
    claim = st.session_state.claim
    if claim:
        loaded = call("GET", f"/claims/{claim['id']}")
        if loaded.ok:
            claim = loaded.json(); st.session_state.claim = claim
        st.subheader(f"Claim #{claim['id']} · {claim['status']}")
        st.write(f"Claimed ₹{claim['claimed_amount']} · Approved ₹{claim['approved_amount']}")
        st.dataframe(claim["items"], use_container_width=True)
        with st.form("add_item"):
            category = st.text_input("Category code")
            expense_date = st.date_input("Expense date").isoformat()
            currency = st.selectbox("Currency", ["INR", "USD", "JPY"])
            amount = st.text_input("Amount")
            description = st.text_input("Description")
            receipt_ref = st.text_input("Receipt reference")
            if st.form_submit_button("Add item"):
                response = call("POST", f"/claims/{claim['id']}/items", headers={"If-Match": f'"{claim["version"]}"'}, json={"category":category,"expense_date":expense_date,"currency":currency,"amount":amount,"description":description,"receipt_ref":receipt_ref or None})
                if response.status_code == 201: st.success("Item added"); st.rerun()
                else: st.error(response.json().get("error", {}).get("message", "Request failed"))
        item_id = st.number_input("Item ID for receipt", min_value=1, step=1)
        receipt = st.file_uploader("Receipt (PDF, PNG or JPEG)")
        if receipt and st.button("Upload receipt"):
            response = call("POST", f"/claims/{claim['id']}/items/{int(item_id)}/receipt", files={"file":(receipt.name,receipt.getvalue(),receipt.type)})
            if response.ok: st.success("Receipt uploaded")
            else: st.error(response.json().get("error", {}).get("message", "Upload failed"))
        if st.button("Submit claim"):
            response = call("POST", f"/claims/{claim['id']}/submit", headers={"If-Match":f'"{claim["version"]}"'})
            if response.ok: st.success("Claim submitted"); st.rerun()
            else: st.error(response.json().get("error", {}).get("message", "Request failed"))
        with st.expander("Manager queue / finance payout"):
            queue = call("GET", "/manager/claims")
            if queue.ok:
                rows = queue.json()
                st.json(rows)
                if rows:
                    selected = st.selectbox("Review claim", rows, format_func=lambda row: f"Claim {row['id']} · {row['emp_code']} · {row['status']}")
                    if st.button("Load for review"):
                        review_response = call("GET", f"/claims/{selected['id']}")
                        if review_response.ok:
                            st.session_state.review_claim = review_response.json()
                    review = st.session_state.get("review_claim")
                    if review:
                        st.dataframe(review["items"], use_container_width=True)
                        item_choice = st.selectbox("Item to disallow", review["items"], format_func=lambda item: f"{item['id']} · {item['category']} · ₹{item['converted_paise']/100:.2f}") if review["items"] else None
                        reason = st.text_input("Disallow reason")
                        if item_choice and st.button("Disallow selected item"):
                            response = call("POST", f"/claims/{review['id']}/items/{item_choice['id']}/disallow", headers={"If-Match":f'"{review["version"]}"'}, json={"reason":reason})
                            if response.ok: st.success("Item disallowed"); st.rerun()
                            else: st.error(response.json().get("error", {}).get("message", "Request failed"))
                        if st.button("Approve selected claim"):
                            response = call("POST", f"/claims/{review['id']}/approve", headers={"If-Match":f'"{review["version"]}"'})
                            if response.ok: st.success("Claim approved"); st.rerun()
                            else: st.error(response.json().get("error", {}).get("message", "Request failed"))
            payout_period = st.text_input("Payout period", "2026-11")
            idem = st.text_input("Idempotency key", "payout-2026-11-a")
            if st.button("Run payout"):
                response = call("POST", "/payouts", headers={"Idempotency-Key":idem}, json={"period":payout_period})
                if response.ok: st.json(response.json())
                else: st.error(response.json().get("error", {}).get("message", "Payout failed"))
