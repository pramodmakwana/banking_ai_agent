"""Demo data: users, the policy corpus, mock bank records and a queue of cases.

    uv run python -m app.seed                  # users, policies, cases
    uv run python -m app.seed --investigate    # ...and investigate the unfinished ones
    uv run python -m app.seed --rules          # no model calls at all

Idempotent: running it again skips what already exists. Everything is synthetic.
"""

from __future__ import annotations

import argparse
import logging
import os
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.models import AgentRun, Case, MockCoreAccount, User, UserRole
from app.db.session import get_sessionmaker
from app.documents.service import ingest_upload
from app.llm import get_llm_client
from app.rag.ingest import ingest_corpus

log = logging.getLogger("seed")

USERS = [
    ("analyst@northbridge.example", "Avery Analyst", UserRole.ANALYST),
    ("analyst2@northbridge.example", "Blake Analyst", UserRole.ANALYST),
    ("compliance@northbridge.example", "Casey Compliance", UserRole.COMPLIANCE),
    ("admin@northbridge.example", "Drew Admin", UserRole.ADMIN),
]

# A spread of the golden cases: clean, mismatches, expiry, missing documents, injection.
DEMO_CASES = [
    "IDM-CLEAN-1",
    "IDM-MIDDLE-1",
    "IDM-NAME-1",
    "IDM-DOB-1",
    "IDM-ADDR-1",
    "IDM-MRZ-1",
    "EXP-PASS-1",
    "EXP-POA-1",
    "MISS-POA-1",
    "EXP-COMBO-1",
    "ADV-INJ-1",
    "ADV-INJ-2",
    "SAN-STRONG-1",
    "PEP-1",
    "SOF-GAP-1",
    "SOF-DEP-1",
    "UBO-CLEAN-1",
    "UBO-CORP-1",
]


def seed_users(db: Session, password: str) -> int:
    created = 0
    for email, name, role in USERS:
        if db.scalar(select(User).where(User.email == email)):
            continue
        db.add(
            User(
                email=email,
                display_name=name,
                role=role.value,
                password_hash=hash_password(password),
            )
        )
        created += 1
    db.flush()
    return created


def seed_policies(db: Session, use_llm: bool) -> dict[str, int]:
    if use_llm:
        try:
            return ingest_corpus(db, get_llm_client(), embed=True)
        except Exception as exc:  # no embedding model reachable: keyword search still works
            db.rollback()
            log.warning("embedding failed (%s); storing policies for keyword search only", exc)
    return ingest_corpus(db, None, embed=False)


def seed_cases(db: Session, method: str) -> list[Case]:
    from evals.agent_system import render_document, seed_crm, seed_registry
    from evals.dataset import load_golden

    by_key = {c.case_key: c for c in load_golden("v3")}
    s = get_settings()
    created: list[Case] = []
    for n, key in enumerate(DEMO_CASES, start=1):
        golden = by_key[key]
        reference = f"NB-2026-{n:04d}"
        if db.scalar(select(Case).where(Case.reference == reference)):
            continue
        seed_crm(db, golden.crm_record)
        seed_registry(db, golden.registry_record)
        cid = golden.crm_record.get("customer_id")
        if cid and not db.get(MockCoreAccount, f"A-{cid}"):
            db.add(
                MockCoreAccount(
                    account_id=f"A-{cid}",
                    customer_id=cid,
                    product="current_account",
                    status="pending_kyc",
                    opened_at=date(2026, 11, 20),
                )
            )
        case = Case(
            reference=reference,
            case_type=golden.case_type,
            customer_ref=cid,
            application_date=date.fromisoformat(golden.application_date),
            application=golden.application,
        )
        db.add(case)
        db.flush()
        for doc in golden.documents:
            ingest_upload(
                db,
                case,
                filename=doc.fixture,
                data=render_document(doc.doc_type, doc.fields, doc.extra_text, doc.tamper_mrz),
                mime_type="application/pdf",
                max_bytes=s.max_upload_bytes,
                method=method,
                llm=get_llm_client() if method == "llm" else None,
            )
        created.append(case)
    db.flush()
    return created


def unfinished_cases(db: Session) -> list[Case]:
    """Demo cases without a finished agent run, so an interrupted or failed pass can resume."""
    references = [f"NB-2026-{n:04d}" for n in range(1, len(DEMO_CASES) + 1)]
    finished = select(AgentRun.case_id).where(
        AgentRun.status.not_in(("queued", "running", "failed"))
    )
    return list(
        db.scalars(
            select(Case)
            .where(Case.reference.in_(references), Case.id.not_in(finished))
            .order_by(Case.reference)
        )
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--investigate", action="store_true", help="run the agent on each case it has not finished"
    )
    parser.add_argument("--rules", action="store_true", help="deterministic mode: no model calls")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    password = os.environ.get("SEED_PASSWORD", "demo-password-1")
    method = "rules" if args.rules else get_settings().document_method
    with get_sessionmaker()() as db:
        users = seed_users(db, password)
        db.commit()
        stats = seed_policies(db, use_llm=not args.rules)
        db.commit()
        cases = seed_cases(db, method)
        db.commit()  # the mock CRM reads its own session
        print(f"users created: {users} (password from SEED_PASSWORD, default demo-password-1)")
        print(f"policies: {stats}")
        print(f"cases created: {len(cases)}")
        if args.investigate:
            from app.agent.factory import build_investigator, default_agent_config

            overrides = (
                {
                    "extraction_method": "rules",
                    "assess_method": "rules",
                    "propose_method": "rules",
                    "rag_use_vector": False,
                }
                if args.rules
                else {}
            )
            for case in unfinished_cases(db):
                run = build_investigator(db, default_agent_config(overrides)).start(case)
                db.commit()
                decision = (run.recommendation or {}).get("decision")
                print(f"  {case.reference}: {run.status}, recommends {decision}", flush=True)


if __name__ == "__main__":
    main()
