Chose strict tenant isolation, integer-cent amounts, bulk partial success, deduplication, historical balances, append-only reversals, audit events, and monthly summaries.
Used SQLite for a runnable zero-infrastructure solution and the X-Firm-ID header for demonstration tenant routing.
Kept authentication, RBAC, retention policy, encryption at rest, and distributed idempotency out of scope for the one-hour challenge.
Multi-currency is isolated by balance and summary currency filters; transfers are represented as signed amounts but not paired ledger entries.
The correction endpoint reverses history but its current placeholder correction row needs a dedicated reversal transaction schema in production.
SQLite is safe under the challenge's concurrency via short transactions and unique constraints, but it is not horizontally scalable.
At 100x load, move to PostgreSQL, pooled connections, read replicas, indexed partitioning, and cached monthly summaries.
