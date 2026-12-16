"""Mock CRM, core banking, document-request and sanctions services (AX-1, AX-2, AX-6).

They behave like simplified real systems: realistic field names, optimistic
versioning on CRM updates, idempotency keys on every write, and failures injected
at a configurable rate so the agent's error handling is exercised.
"""
