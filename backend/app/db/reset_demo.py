"""Reset the demo to a clean state with one command (``make reset-demo``).

    uv run python -m app.db.reset_demo --yes --upload [--personal-loans] [--fake-reader]

It empties the database, removes the files stored in S3, and rebuilds the demo: the demo users, the
two cases with their profiles (Daniel Reyes, Pillar 1, and Angela Whitfield, Pillar 2) and Angela's
simulated loan record. It seeds no result: every hardship profile, budget, waterfall and report
comes from a run a person starts. With ``--upload`` it also uploads each borrower's generated
documents and reads them straight away, in this process, with no Redis and no worker
(``--fake-reader`` uses the rule-based reader, for when no model provider works). Run ``make data``
first to generate the documents.

With ``--personal-loans`` it also files the three Barbados applications of
``data/synthetic/barbados.py`` as their borrowers would, through the portal service: account,
answers, consents, documents, submit. No memo is drafted and nothing is recorded on them.
Each borrower signs in with their address at
example.test (for example ``trevor.boyce@example.test``) and ``BORROWER_PASSWORD``.

The database is emptied by dropping its schemas and applying the migrations again: the audit table
refuses DELETE and TRUNCATE on purpose, so this is also the only way to clear its history. That
makes this script destructive, so it needs ``--yes`` and refuses any database that is not local.
Restart the api and worker afterwards, so that they do not hold on to the old tables.

Everything is synthetic. Nothing here calls a model unless ``--upload`` or ``--personal-loans``
runs without ``--fake-reader`` and ``PIPELINE_LLM`` allows it.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import logging
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.demo.loan_record import seed_loan_record
from app.db.demo.servicing import seed_servicing_accounts
from app.db.enums import EmploymentType, Pillar, SuppliedBy
from app.db.seed import (
    DEMO_CASES,
    DEMO_USERS,
    case_id,
    keep_only_admin_accounts,
    seed,
    user_id,
)
from app.services import cases as case_service
from app.services import documents as document_service
from app.services import portal
from app.services.fake_reader import FakeClassifier, FakeExtractor
from app.services.ingestion_config import IngestionConfig, get_ingestion_config
from app.services.portal_config import get_portal_config
from app.services.security import CurrentUser
from app.settings import REPO_ROOT, get_settings
from app.storage import Storage, StorageError
from app.worker import process_documents

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[2]
SYNTHETIC_DIR = REPO_ROOT / "data" / "synthetic"
SCENARIOS_DIR = SYNTHETIC_DIR / "scenarios"
DEFAULT_RENDERED_DIR = SYNTHETIC_DIR / "rendered"
# Hosts that are this machine or the compose network. Anything else could be someone's real data.
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "postgres"})
# The portal wants eight characters or more, so DEMO_PASSWORD ("demo") cannot be used here.
BORROWER_PASSWORD = "demo-borrower"


class ResetError(Exception):
    """The reset cannot run as asked; the message says what to do."""


class UnsafeTargetError(ResetError):
    """The database is not local."""


@dataclass(frozen=True)
class ResetSummary:
    users: int
    cases: int
    documents: int
    files_deleted: int
    seconds: float
    applications: int = 0  # personal loans filed


@dataclass(frozen=True)
class Scenario:
    """One demo borrower: the case they belong to and the folder of their generated documents."""

    folder: str  # also the scenario file's name, e.g. "daniel_reyes"
    title: str
    name: str
    pillar: Pillar
    reference_date: date

    @property
    def case_id(self) -> uuid.UUID:
        return case_id(self.title)


def check_target(database_url: str) -> None:
    """Refuse a database that is not on this machine. The password is never echoed."""
    host = make_url(database_url).host
    if host is not None and host not in LOCAL_HOSTS:
        raise UnsafeTargetError(
            f"refusing to reset a database on {host!r}: only a local database "
            f"({', '.join(sorted(LOCAL_HOSTS))}) may be emptied"
        )


def load_scenarios() -> list[Scenario]:
    """The two demo borrowers, from ``data/synthetic/scenarios``."""
    titles = {title for title, *_ in DEMO_CASES}
    found: list[Scenario] = []
    for path in sorted(SCENARIOS_DIR.glob("*.json")):
        borrower = json.loads(path.read_text(encoding="utf-8"))["borrower"]
        if borrower["case_title"] not in titles:
            raise ResetError(f"{path.name}: case {borrower['case_title']!r} is not a demo case")
        found.append(
            Scenario(
                folder=path.stem,
                title=borrower["case_title"],
                name=borrower["name"],
                pillar=Pillar(borrower["pillar"]),
                reference_date=date.fromisoformat(borrower["reference_date"]),
            )
        )
    return found


# --- 1. the files ---------------------------------------------------------------------------


async def _stored_keys(url: str) -> list[str]:
    """Every S3 key the database knows about (originals and page images); none if no tables yet."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            tables = (
                await connection.execute(
                    sa.text(
                        "SELECT to_regclass('public.documents') IS NOT NULL "
                        "AND to_regclass('public.pages') IS NOT NULL"
                    )
                )
            ).scalar_one()
            if not tables:
                return []
            originals = await connection.execute(sa.text("SELECT s3_key FROM documents"))
            images = await connection.execute(sa.text("SELECT image_s3_key FROM pages"))
            return [row[0] for row in originals] + [row[0] for row in images]
    finally:
        await engine.dispose()


def _delete_stored_files(storage: Storage, keys: list[str]) -> int:
    """Remove the files; a failure is logged and counted, never a reason to stop the reset."""
    deleted = failed = 0
    for key in keys:
        try:
            storage.delete(key)
            deleted += 1
        except StorageError as exc:
            failed += 1
            logger.warning("could not remove a stored file: %s", exc)
    if failed:
        logger.warning("%d stored file(s) could not be removed", failed)
    return deleted


# --- 2. the schema --------------------------------------------------------------------------


def _alembic_config(url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option(
        "script_location", (BACKEND_DIR / "app" / "db" / "migrations").as_posix()
    )
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    config.attributes["configure_logger"] = False
    return config


async def _drop_schemas(url: str) -> None:
    """Remove everything the migrations made; ``0001`` brings the extensions back."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            for statement in (
                "DROP SCHEMA IF EXISTS sap CASCADE",
                "DROP SCHEMA IF EXISTS public CASCADE",
                "CREATE SCHEMA public",
            ):
                await connection.execute(sa.text(statement))
    finally:
        await engine.dispose()


def _recreate_schema(url: str) -> None:
    """Drop the tables, then apply every migration. Alembic needs to run outside an event loop.

    Not a downgrade: some downgrades cannot run once there is data (``0041`` deletes borrower
    accounts that other rows still point at).
    """
    asyncio.run(_drop_schemas(url))
    command.upgrade(_alembic_config(url), "head")


# --- 3. the demo data -----------------------------------------------------------------------


class _InlineQueue:
    """Remembers what an upload queued. The reset reads the documents itself, so nothing runs it."""

    async def enqueue(self, function: str, *args: Any, job_id: str) -> None:
        return None


def _user_for(title: str) -> CurrentUser:
    """The seeded user who owns a demo case, as a logged-in user."""
    username = next(creator for t, _, _, creator in DEMO_CASES if t == title)
    name, role = next((n, r) for u, n, r in DEMO_USERS if u == username)
    return CurrentUser(id=str(user_id(username)), name=name, role=role)


async def _set_profile(session: AsyncSession, scenario: Scenario) -> None:
    # Both demo borrowers are wage earners (pay stubs, W-2); the scenario files do not say so.
    view = await case_service.set_profile(
        session,
        _user_for(scenario.title),
        scenario.case_id,
        borrower_names=[scenario.name],
        employment_type=EmploymentType.WAGE_EARNER,
        reference_date=scenario.reference_date,
    )
    if view is None:
        raise ResetError(f"the demo case {scenario.title!r} was not created")


async def _upload_and_read(
    factory: async_sessionmaker[AsyncSession],
    storage: Storage,
    scenario: Scenario,
    rendered_dir: Path,
    config: IngestionConfig,
    *,
    fake_reader: bool,
) -> int:
    """Upload a borrower's clean documents (not ``withheld/`` or the broken set), then read them."""
    files = sorted((rendered_dir / scenario.folder).glob("*.pdf"))
    validated = [
        document_service.validate_file(f.name, f.read_bytes(), config.max_file_bytes) for f in files
    ]
    async with factory() as session:
        outcome = await document_service.upload_documents(
            session,
            storage,
            _InlineQueue(),
            _user_for(scenario.title),
            scenario.case_id,
            validated,
            None,
        )
    await _read(factory, storage, config, outcome, fake_reader=fake_reader)
    return len(outcome.documents)


async def _read(
    factory: async_sessionmaker[AsyncSession],
    storage: Storage,
    config: IngestionConfig,
    outcome: document_service.UploadResult,
    *,
    fake_reader: bool,
) -> None:
    """Do the worker's reading job here and now."""
    context: dict[str, Any] = {
        "storage": storage,
        "session_factory": factory,
        "ingestion_config": config,
    }
    if fake_reader:
        context |= {"classifier": FakeClassifier(), "extractor": FakeExtractor()}
    await process_documents(
        context, str(outcome.job.id), [str(view.document.id) for view in outcome.documents]
    )


def _barbados() -> Any:
    """The applicants live with the other synthetic data, outside the backend package."""
    data_dir = str(REPO_ROOT / "data")
    if data_dir not in sys.path:
        sys.path.append(data_dir)
    return importlib.import_module("synthetic.barbados")


async def _file_application(
    factory: async_sessionmaker[AsyncSession],
    storage: Storage,
    applicant: Any,
    config: IngestionConfig,
    *,
    fake_reader: bool,
) -> int:
    """One personal loan, from sign-up to submit. Returns how many documents it holds."""
    barbados = _barbados()
    async with factory() as session:
        account = await portal.register(
            session,
            email=f"{applicant.slug.replace('_', '.')}@example.test",
            name=applicant.name,
            password=BORROWER_PASSWORD,
        )
        user = CurrentUser(id=str(account.id), name=account.name, role=account.role)
        case = await portal.start(session, user, "personal_loan")
        _, application = await portal.owned(session, user, case.id)
        await portal.save_answers(
            session,
            user,
            case,
            application,
            answers=barbados.answers(applicant),
            amount=Decimal(applicant.amount),
            term_months=applicant.term,
            purpose=applicant.purpose,
        )
        await portal.give_consent(
            session, user, case, [c.key for c in get_portal_config().consents]
        )
        await session.commit()
        case_ref, new_case_id = case.case_ref, case.id

    validated = [
        document_service.validate_file(name, data, config.max_file_bytes)
        for name, data in barbados.documents(applicant).items()
    ]
    async with factory() as session:
        outcome = await document_service.upload_documents(
            session,
            storage,
            _InlineQueue(),
            user,
            new_case_id,
            validated,
            None,
            SuppliedBy.BORROWER,
        )
    await _read(factory, storage, config, outcome, fake_reader=fake_reader)

    async with factory() as session:
        case, application = await portal.owned(session, user, new_case_id)
        try:
            # A reading warning must not stop the reset: the file shows it to staff anyway.
            await portal.submit(session, user, case, application, send_anyway=True)
        except portal.PortalError as exc:
            raise ResetError(
                f"{case_ref} ({applicant.name}) could not be submitted: {exc.message} "
                "Run the reset again with --fake-reader."
            ) from None
        await session.commit()
    return len(outcome.documents)


async def _populate(
    url: str,
    storage: Storage,
    scenarios: list[Scenario],
    *,
    upload: bool,
    personal_loans: bool,
    fake_reader: bool,
    rendered_dir: Path,
    config: IngestionConfig,
) -> tuple[int, int, int, int]:
    """Seed users, cases and profiles; optionally upload and read; seed the loan record."""
    engine = create_async_engine(url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            seeded = await seed(session, get_settings().demo_password.get_secret_value())
            for scenario in scenarios:
                await _set_profile(session, scenario)
            await session.commit()
        documents = 0
        if upload:
            for scenario in scenarios:
                documents += await _upload_and_read(
                    factory, storage, scenario, rendered_dir, config, fake_reader=fake_reader
                )
        async with factory() as session:
            for scenario in scenarios:
                if scenario.pillar is Pillar.LOSS_MITIGATION:
                    record = json.loads(
                        (SCENARIOS_DIR / f"{scenario.folder}.json").read_text(encoding="utf-8")
                    )["loan_record"]
                    await seed_loan_record(session, scenario.case_id, record)
            await keep_only_admin_accounts(session)
            await seed_servicing_accounts(session)
            await session.commit()
        applications = 0
        if personal_loans:
            for applicant in _barbados().APPLICANTS:
                documents += await _file_application(
                    factory, storage, applicant, config, fake_reader=fake_reader
                )
                applications += 1
        return seeded.users_created, seeded.cases_created, documents, applications
    finally:
        await engine.dispose()


# --- the whole reset ------------------------------------------------------------------------


def reset_demo(
    database_url: str,
    storage: Storage,
    *,
    upload: bool = False,
    personal_loans: bool = False,
    fake_reader: bool = False,
    rendered_dir: Path | None = None,
    ingestion_config: IngestionConfig | None = None,
) -> ResetSummary:
    """Empty the database and the stored files, then rebuild the demo. See the module docstring."""
    started = time.monotonic()
    check_target(database_url)
    rendered = rendered_dir or DEFAULT_RENDERED_DIR
    config = ingestion_config or get_ingestion_config()
    scenarios = load_scenarios()

    # Check what the upload needs before anything is emptied.
    if upload or personal_loans:
        try:
            _ = storage.bucket  # raises when S3_BUCKET is not set
        except StorageError:
            raise ResetError(
                "uploading needs S3_BUCKET (and AWS access) to be set in .env"
            ) from None
    if upload and not any(list((rendered / s.folder).glob("*.pdf")) for s in scenarios):
        raise ResetError(f"no generated documents in {rendered}; run `make data` first")

    keys = asyncio.run(_stored_keys(database_url))
    files_deleted = _delete_stored_files(storage, keys)
    _recreate_schema(database_url)
    users, cases, documents, applications = asyncio.run(
        _populate(
            database_url,
            storage,
            scenarios,
            upload=upload,
            personal_loans=personal_loans,
            fake_reader=fake_reader,
            rendered_dir=rendered,
            config=config,
        )
    )
    return ResetSummary(
        users=users,
        cases=cases,
        documents=documents,
        files_deleted=files_deleted,
        seconds=time.monotonic() - started,
        applications=applications,
    )


# --- command line ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.db.reset_demo",
        description="Empty the demo database and stored files, then rebuild the demo.",
    )
    parser.add_argument("--yes", action="store_true", help="confirm that the database is emptied")
    parser.add_argument(
        "--upload", action="store_true", help="also upload and read each borrower's documents"
    )
    parser.add_argument(
        "--personal-loans",
        action="store_true",
        help="also file the three Barbados personal loan applications, with their documents",
    )
    parser.add_argument(
        "--fake-reader",
        action="store_true",
        help="read documents with the rule-based reader instead of a model provider",
    )
    parser.add_argument(
        "--rendered-dir",
        type=Path,
        default=None,
        help=f"generated documents (default {DEFAULT_RENDERED_DIR})",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.yes:
        parser.error("this empties the database and the stored files: pass --yes to confirm")
    settings = get_settings()
    print("Resetting the demo ...", flush=True)
    try:
        summary = reset_demo(
            settings.database_url,
            Storage(settings),
            upload=args.upload,
            personal_loans=args.personal_loans,
            fake_reader=args.fake_reader,
            rendered_dir=args.rendered_dir,
        )
    except ResetError as exc:
        print(f"Reset stopped: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
    print(
        f"Done in {summary.seconds:.0f} s: {summary.users} users, {summary.cases} cases, "
        f"{summary.documents} documents uploaded, {summary.files_deleted} old file(s) removed."
    )
    if summary.applications:
        print(
            f"{summary.applications} personal loan applications filed. Borrowers sign in as "
            f"marcus.alleyne@, shanelle.greenidge@ or trevor.boyce@example.test, "
            f"password {BORROWER_PASSWORD!r}."
        )


if __name__ == "__main__":
    main()
