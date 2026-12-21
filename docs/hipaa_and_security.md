# HIPAA-aware design

This repository contains **only synthetic data**. It never needs, stores, or processes
protected health information (PHI). It is nonetheless built the way a pipeline that *will*
touch PHI should be built, so moving to real data is a matter of configuration and
infrastructure, not a rewrite.

## What the code already does

| Practice | Implementation |
|---|---|
| No direct identifiers modeled | No names, addresses, phone numbers, emails, SSNs or MRNs anywhere in the schema; a test asserts this |
| Safe Harbor-style generalization | Geography limited to 3-digit ZIP; ages over 89 capped at 90 in `fct_readmissions` |
| Minimum necessary | Marts expose only the columns each use case needs; protected attributes are excluded from model features |
| No PHI in logs | Logs carry counts, table names and timings, never row values; JSON log format for central aggregation |
| No data in git | `.gitignore` excludes `data/` and `artifacts/`; a pre-commit hook blocks committing CSV, Parquet, DuckDB or Excel files |
| Small-cell suppression | The fairness report hides metrics for groups below `min_group_size` |
| Traceability | `audit.load_log` records a SHA-256 checksum per file; `audit.dq_results` records every check run |
| Least-privilege container | The Docker image runs as a non-root user with data on mounted volumes |
| Secrets via environment | All paths and settings come from environment variables; nothing sensitive is in code or config |

## What a real deployment adds

1. **Business Associate Agreement (BAA)** with every vendor that stores or processes PHI
   (cloud provider, warehouse, logging, backups).
2. **Encryption** at rest (encrypted volumes or managed warehouse encryption, KMS-managed
   keys) and in transit (TLS for every connection).
3. **Access control**: role-based access, separate roles for engineering and analytics,
   row- or column-level security for identifiers, MFA, quarterly access reviews.
4. **Audit logging** of who queried what and when, retained per policy (commonly six years).
5. **De-identification** before analytics, by Safe Harbor (remove the 18 identifiers) or
   Expert Determination, plus date shifting per patient if exact dates are not needed.
6. **Environment separation**: no PHI in dev or CI; use this synthetic generator for both.
7. **Model governance**: documented intended use (see the model card), human review of
   high-risk flags, periodic fairness and drift re-audits, and a process to retire the model.
8. **Incident response and breach notification** procedures aligned with the HIPAA Breach
   Notification Rule.

This document is an engineering checklist, not legal advice.
