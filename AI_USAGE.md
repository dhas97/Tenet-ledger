Tools: GitHub Copilot via VS Code; no external code sources used.
Prompt: Implement the Tenant Ledger backend challenge using FastAPI, SQLite, and pytest, with tenant isolation and robust money handling.
I added integer-cent storage, explicit currency validation, and partial bulk responses instead of accepting floating-point amounts.
I added append-only correction and audit patterns; review is still required before production deployment.
I rejected using client names or unbounded text for tenant identity and kept opaque references as the account key.
