# Expense Claim Platform

Internal expense claim API and a small browser UI. SQLite database filename: `expense_claims.sqlite3` (created next to `db.py` by default). Set `EXPENSE_DB` and `EXPENSE_UPLOAD_DIR` to use another database or receipt folder. Set `JWT_SECRET` to a long random secret before starting the API.

## Install and run

From this directory, create/activate a virtual environment, then run `pip install -r requirements.txt`.

Start the API with `JWT_SECRET='replace-with-a-long-secret' uvicorn section_c.app:app --reload` from the project root. Start the browser frontend in another terminal with `streamlit run section_c/frontend/frontend.py`. The UI supports login, opening a claim, adding items, uploading receipts, submitting, viewing the manager queue, and running a payout.

## Data and users

From `section_c/`, run `python manage.py create-finance-user ARC-3001` to create the initial finance account. Its initial password is `ChangeMe123!`; change it before normal use. Load the supplied master data with `python manage.py seed /path/to/section_c/seed_data.json`. The seed loader imports employees, categories/category limits, and FX rates from JSON and reports where receipt files are expected. Receipt files are attached to claim items through the upload API; they are never copied into the source data kit. The app stores accepted uploads under `section_c/uploads/` by default.

Run the automated tests with `pytest section_c/tests` from the project root.

## Concurrent payouts

SQLite serializes writers; the payout service starts an explicit `BEGIN IMMEDIATE` transaction, checks the unique idempotency key, creates the batch and payout lines, and marks claims paid within the same transaction. A second simultaneous writer waits for the first transaction, then sees the committed idempotency key or paid claim state. A failure while inserting any line rolls the whole transaction back, so no claim is marked paid without its batch line. The connection also sets a busy timeout. This provides safe local concurrency but throughput is limited by SQLite's single-writer model.

For PostgreSQL, I would use a connection pool, `SELECT ... FOR UPDATE` on eligible claims and idempotency keys, a unique constraint on the key and claim line, and `SERIALIZABLE` or carefully scoped `READ COMMITTED` transactions with retry handling for serialization/deadlock errors. The database constraints and atomic batch/line/status transaction would remain the final protection against duplicate payment.

## API notes

All authenticated routes require a bearer token. Login uses `POST /auth/login`; finance master data uses `POST /employees`, `PUT /employees/{emp_code}/manager`, `POST /categories`, and `POST /fx-rates`. Claims use `POST /claims`, `GET /claims/{id}`, `POST /claims/{id}/items`, item receipt endpoints, and `POST /claims/{id}/submit`, `/approve`, `/reject`; write operations use the current quoted version in `If-Match`. Finance payout uses `POST /payouts` with `Idempotency-Key` and `GET /payouts/{id}`. Errors use `{"error":{"code":"...","message":"..."}}`.
