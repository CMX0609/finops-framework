"""finops-common: shared code for every finops-framework Lambda (Plan 6.0_Final).

Packaged as the Lambda Layer finops-common. Lambda extracts the layer to /opt,
and /opt/python is on sys.path, so functions simply `import finops_common`.

Modules:
    constants  statuses, waste types, scan results, control tags
    log        structured JSON logger
    settings   parameters read from environment variables (TEST/STANDARD)
    regions    region iterator that reports which regions scanned cleanly
    prices     static price table dated 2026-11-22, the cost formulas and the
               saving formulas the remediator records (1.3.0, Step 3.6)
    state      transition table and conditional writes to finops-resource-state,
               plus the remediator's alert, claim and sweep writes (Phase 3)
    plans      mode table (design document Section 8): planned action and gate
    tokens     approval tokens: random ID + HMAC-SHA256 signature, signing-key cache
    approvals  finops-approvals: create, get, exists, one-time consume
    text       SNS subject limit (99 UTF-8 bytes) and shorten() with "…" (1.4.0)
"""

__version__ = "1.4.0"
