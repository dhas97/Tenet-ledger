# Tenant Ledger
Requires Python 3.11+. Install dependencies: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
Run the API: `LEDGER_DB=tenant_ledger.db .venv/bin/uvicorn app:app --reload` (docs: http://127.0.0.1:8000/docs)
Run tests: `.venv/bin/pytest -q`
