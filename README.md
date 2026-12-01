python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
LEDGER_DB=tenant_ledger.db .venv/bin/uvicorn app:app --reload
.venv/bin/pytest -q
# Tenet-ledger
