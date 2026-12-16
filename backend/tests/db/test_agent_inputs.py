"""Running the analyses a report is built on, before the agents start (plan step 4b).

The agents read stored results only, so ``ensure_inputs`` makes sure income, credit and asset
analyses are stored and current: it runs what is missing or stale, in order, and nothing else. The
decisions are tested with stand-in runners that only record that they ran; the real services are
run end to end in the last group. Nothing here starts document processing, and an analysis that
fails never stops the others.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents import jobs, prerequisites
from app.agents.common.dossier import UNDERWRITING_FEATURES, build_dossier
from app.agents.config import InputsSettings, get_agents_config
from app.agents.jobs import run_agents_job
from app.agents.prerequisites import NO_DOCUMENTS, ensure_inputs
from app.db.enums import AnalysisFeature, AnalysisStatus, JobStatus
from app.db.models import AnalysisRun, Job, LoanScenario
from app.db.seed import seed
from app.services import report_writer
from app.services.analysis_config import AnalysisConfig, get_analysis_config
from app.services.transaction_labels import FakeLabeller
from tests.db.test_agents import DANIEL, classic_config
from tests.db.test_asset_api import seed_all, seed_income_documents

INCOME, CREDIT, ASSETS = AnalysisFeature.INCOME, AnalysisFeature.CREDIT, AnalysisFeature.ASSETS
LATER = datetime.now(UTC) + timedelta(hours=1)


@pytest.fixture(autouse=True)
async def seeded(session: AsyncSession) -> None:
    await seed(session, "demo-pass")


@pytest.fixture
async def documents(session: AsyncSession) -> None:
    """Daniel's income documents: the case has documents that were read."""
    await seed_income_documents(session)


def settings(**changes: Any) -> InputsSettings:
    return get_agents_config().inputs.model_copy(update={"auto_run": True, **changes})


class Runners:
    """Stand-ins for the three analyses: record that they ran, and store a finished run."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, fail: set[str] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail = fail or set()
        for feature in (INCOME, CREDIT, ASSETS):
            kind, _ = prerequisites.RUNNERS[feature]
            monkeypatch.setitem(prerequisites.RUNNERS, feature, (kind, self.runner(feature)))

    def runner(self, feature: AnalysisFeature) -> Any:
        async def run(
            factory: async_sessionmaker[AsyncSession],
            job_id: uuid.UUID,
            run_id: uuid.UUID,
            **options: Any,
        ) -> None:
            self.calls.append((feature.value, options))
            ok = feature.value not in self.fail
            async with factory() as session:
                job, row = await session.get(Job, job_id), await session.get(AnalysisRun, run_id)
                assert job is not None and row is not None
                row.status = AnalysisStatus.SUCCEEDED if ok else AnalysisStatus.FAILED
                row.finished_at = datetime.now(UTC)
                cfg = get_analysis_config()
                row.config_versions = AnalysisConfig.snapshot(cfg.uses()) if ok else {}
                job.status = JobStatus.SUCCEEDED if ok else JobStatus.FAILED
                await session.commit()

        return run

    @property
    def order(self) -> list[str]:
        return [name for name, _ in self.calls]


@pytest.fixture
def runners(monkeypatch: pytest.MonkeyPatch) -> Runners:
    return Runners(monkeypatch)


async def ensure(
    session_factory: async_sessionmaker[AsyncSession], **options: Any
) -> prerequisites.InputsReport:
    inputs = options.pop("settings", settings())
    return await ensure_inputs(session_factory, DANIEL, None, inputs, **options)


# --- missing analyses --------------------------------------------------------------------------


@pytest.mark.usefixtures("documents")
async def test_a_case_with_no_analyses_runs_income_credit_then_assets_in_that_order(
    session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    report = await ensure(session_factory)

    assert runners.order == ["income", "credit", "assets"]  # assets reads the other two
    assert report.ran == [
        {"feature": "income", "reason": "missing", "status": "succeeded"},
        {"feature": "credit", "reason": "missing", "status": "succeeded"},
        {"feature": "assets", "reason": "missing", "status": "succeeded"},
    ]
    assert report.fresh == [] and report.blocked is None and not report.skipped


@pytest.mark.usefixtures("documents")
async def test_each_run_is_recorded_like_one_a_person_started_with_a_job_and_an_audit_row(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    await ensure(session_factory)

    runs = (
        await session.execute(
            sa.select(AnalysisRun)
            .where(AnalysisRun.case_id == DANIEL, AnalysisRun.job_id.is_not(None))
            .order_by(AnalysisRun.started_at.desc())
            .limit(3)
        )
    ).scalars()
    assert {r.feature for r in runs} == {INCOME, CREDIT, ASSETS}
    actions = await session.execute(
        sa.text(
            "SELECT action, after FROM audit_events WHERE case_id = :c "
            "AND action LIKE '%.run_requested' ORDER BY id DESC LIMIT 3"
        ),
        {"c": DANIEL},
    )
    rows = actions.all()
    assert {r.action for r in rows} == {
        "income.run_requested",
        "credit.run_requested",
        "assets.run_requested",
    }
    assert all(r.after["by"] == "agents" and r.after["reason"] == "missing" for r in rows)


@pytest.mark.usefixtures("documents")
async def test_the_labeller_goes_only_to_the_asset_analysis(
    session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    labeller = FakeLabeller()

    await ensure(session_factory, labeller=labeller)

    options = dict(runners.calls)
    assert options["assets"]["labeller"] is labeller
    assert "labeller" not in options["income"] and "labeller" not in options["credit"]
    assert all("config" in o for o in options.values())  # the same settings for every analysis


# --- up to date --------------------------------------------------------------------------------


@pytest.mark.usefixtures("documents")
async def test_analyses_that_are_up_to_date_are_not_run_again(
    session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    await ensure(session_factory)
    runners.calls.clear()

    report = await ensure(session_factory)

    assert runners.calls == [] and report.ran == []
    assert report.fresh == ["income", "credit", "assets"]


@pytest.mark.usefixtures("documents")
async def test_a_failed_run_is_not_a_stored_result_so_the_analysis_runs_again(
    session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    Runners(monkeypatch, fail={"credit"})
    await ensure(session_factory)
    fixed = Runners(monkeypatch)

    report = await ensure(session_factory)

    assert fixed.order == ["credit", "assets"]  # credit had no success; assets read a failed one
    assert report.fresh == ["income"]


# --- stale analyses ----------------------------------------------------------------------------


async def stale_after(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    runners: Runners,
    change: str,
    **params: Any,
) -> prerequisites.InputsReport:
    """Run everything, change something the analyses read, and ensure again."""
    await ensure(session_factory)
    runners.calls.clear()
    await session.execute(sa.text(change), {"c": DANIEL, "t": LATER, **params})
    await session.flush()
    return await ensure(session_factory)


@pytest.mark.usefixtures("documents")
async def test_a_document_added_after_the_runs_makes_every_analysis_stale(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    report = await stale_after(
        session,
        session_factory,
        runners,
        "UPDATE documents SET created_at = :t WHERE id = "
        "(SELECT id FROM documents WHERE case_id = :c LIMIT 1)",
    )

    assert runners.order == ["income", "credit", "assets"]
    assert [r["reason"] for r in report.ran] == ["stale: a document was added after it ran"] * 3


@pytest.mark.usefixtures("documents")
async def test_a_document_read_again_makes_the_analyses_stale(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    report = await stale_after(
        session,
        session_factory,
        runners,
        "UPDATE extraction_runs SET created_at = :t WHERE document_id IN "
        "(SELECT id FROM documents WHERE case_id = :c)",
    )

    assert runners.order == ["income", "credit", "assets"]
    assert report.ran[0]["reason"] == "stale: a document was read again after it ran"


@pytest.mark.usefixtures("documents")
async def test_a_corrected_value_makes_the_analyses_stale(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    report = await stale_after(
        session,
        session_factory,
        runners,
        "UPDATE fields SET reviewed_at = :t WHERE id = (SELECT f.id FROM fields f "
        "JOIN documents d ON d.id = f.document_id WHERE d.case_id = :c LIMIT 1)",
    )

    assert runners.order == ["income", "credit", "assets"]
    assert report.ran[0]["reason"] == "stale: a value was corrected after it ran"


@pytest.mark.usefixtures("documents")
async def test_a_changed_loan_scenario_makes_only_the_asset_analysis_stale(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    await session.merge(
        LoanScenario(
            case_id=DANIEL,
            purpose="purchase",
            occupancy="primary",
            property_value=400000,
            loan_amount=320000,
            proposed_housing_payment=1980,
            funds_to_close=36500,
        )
    )
    await session.flush()

    report = await stale_after(
        session,
        session_factory,
        runners,
        "UPDATE loan_scenarios SET updated_at = :t WHERE case_id = :c",
    )

    assert runners.order == ["assets"]  # the scenario is not something income or credit read
    assert report.ran == [
        {
            "feature": "assets",
            "reason": "stale: the loan scenario changed after it ran",
            "status": "succeeded",
        }
    ]
    assert report.fresh == ["income", "credit"]


@pytest.mark.usefixtures("documents")
async def test_a_newer_income_or_credit_analysis_makes_the_asset_analysis_stale(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    await ensure(session_factory)
    runners.calls.clear()
    session.add(
        AnalysisRun(
            case_id=DANIEL,
            feature=INCOME,
            status=AnalysisStatus.SUCCEEDED,
            started_at=LATER,
            finished_at=LATER,
            config_versions=AnalysisConfig.snapshot(get_analysis_config().uses()),
        )
    )
    await session.flush()

    report = await ensure(session_factory)

    assert runners.order == ["assets"]
    assert report.ran[0]["reason"] == "stale: the income analysis is newer"


@pytest.mark.usefixtures("documents")
async def test_a_run_made_under_other_analysis_settings_is_stale(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    await ensure(session_factory)
    runners.calls.clear()
    await session.execute(
        sa.text(
            "UPDATE analysis_runs SET config_versions = '{}'::jsonb "
            "WHERE case_id = :c AND feature = 'credit' AND job_id IS NOT NULL"
        ),
        {"c": DANIEL},
    )
    await session.flush()

    report = await ensure(session_factory)

    assert runners.order == ["credit", "assets"]  # and assets, which reads credit
    assert report.ran[0]["reason"] == "stale: the analysis settings changed"


@pytest.mark.usefixtures("documents")
async def test_with_staleness_off_only_a_missing_analysis_is_run(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    off = settings(stale_after_input_change=False)
    await ensure(session_factory, settings=off)
    runners.calls.clear()
    await session.execute(
        sa.text("UPDATE documents SET created_at = :t WHERE case_id = :c"),
        {"c": DANIEL, "t": LATER},
    )
    await session.flush()

    report = await ensure(session_factory, settings=off)

    assert runners.calls == [] and report.fresh == ["income", "credit", "assets"]


# --- what is not run ---------------------------------------------------------------------------


@pytest.mark.usefixtures("documents")
async def test_an_analysis_already_running_is_not_started_a_second_time(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    session.add(
        AnalysisRun(
            case_id=DANIEL,
            feature=INCOME,
            status=AnalysisStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
    )
    await session.flush()

    report = await ensure(session_factory)

    assert "income" not in runners.order
    assert report.ran[0] == {"feature": "income", "reason": "missing", "status": "already running"}
    assert runners.order == ["credit", "assets"]


@pytest.mark.usefixtures("documents")
async def test_a_run_that_has_been_running_longer_than_a_job_may_is_a_crashed_one(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    session.add(
        AnalysisRun(
            case_id=DANIEL,
            feature=INCOME,
            status=AnalysisStatus.RUNNING,
            started_at=datetime.now(UTC) - timedelta(days=1),
        )
    )
    await session.flush()

    await ensure(session_factory)

    assert runners.order[0] == "income"  # not waited for


async def test_a_case_with_no_document_read_yet_is_blocked_and_nothing_is_run(
    session_factory: async_sessionmaker[AsyncSession], runners: Runners, case_id: uuid.UUID
) -> None:
    report = await ensure_inputs(session_factory, case_id, None, settings())

    assert report.blocked == NO_DOCUMENTS
    assert runners.calls == [] and report.ran == []


@pytest.mark.usefixtures("documents")
async def test_with_auto_run_off_or_for_loss_mitigation_nothing_is_run(
    session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    off = await ensure(session_factory, settings=settings(auto_run=False))
    lm = await ensure(session_factory, kind="lm")

    assert off.skipped and lm.skipped and runners.calls == []


# --- failures ----------------------------------------------------------------------------------


@pytest.mark.usefixtures("documents")
async def test_an_analysis_that_fails_is_recorded_and_the_others_still_run(
    session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = Runners(monkeypatch, fail={"credit"})

    report = await ensure(session_factory)

    assert broken.order == ["income", "credit", "assets"]
    assert [(r["feature"], r["status"]) for r in report.ran] == [
        ("income", "succeeded"),
        ("credit", "failed"),
        ("assets", "succeeded"),
    ]


@pytest.mark.usefixtures("documents")
async def test_a_runner_that_raises_is_a_failed_analysis_not_a_failed_stage(
    session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def explodes(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the database went away")

    Runners(monkeypatch)
    monkeypatch.setitem(prerequisites.RUNNERS, INCOME, (prerequisites.RUNNERS[INCOME][0], explodes))

    report = await ensure(session_factory)

    assert report.ran[0] == {"feature": "income", "reason": "missing", "status": "failed"}
    assert [r["feature"] for r in report.ran] == ["income", "credit", "assets"]


@pytest.mark.usefixtures("documents")
async def test_progress_is_told_before_each_analysis_and_stays_below_the_graphs_first_stage(
    session_factory: async_sessionmaker[AsyncSession], runners: Runners
) -> None:
    seen: list[tuple[str, float]] = []

    async def progress(stage: str, value: float) -> None:
        seen.append((stage, value))

    await ensure(session_factory, progress=progress)

    assert [s for s, _ in seen] == [
        "running income analysis",
        "running credit analysis",
        "running assets analysis",
    ]
    values = [v for _, v in seen]
    assert values == sorted(values) and values[0] > 0 and values[-1] < 0.1


async def test_the_settings_refuse_assets_before_the_analyses_it_reads() -> None:
    with pytest.raises(ValueError, match="before it"):
        InputsSettings(
            auto_run=True,
            stale_after_input_change=True,
            underwriting=[ASSETS, INCOME, CREDIT],
        )
    with pytest.raises(ValueError, match="each once"):
        InputsSettings(auto_run=True, stale_after_input_change=True, underwriting=[INCOME, INCOME])
    ok = InputsSettings(auto_run=True, stale_after_input_change=True, underwriting=[INCOME])
    assert ok.underwriting == [INCOME]  # income alone is fine; assets is optional


# --- the real services -------------------------------------------------------------------------


async def test_a_fresh_case_gets_its_real_analyses_and_the_dossier_sees_their_figures(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await seed_all(session)

    report = await ensure_inputs(session_factory, DANIEL, None, settings(), labeller=FakeLabeller())

    assert [(r["feature"], r["status"]) for r in report.ran] == [
        ("income", "succeeded"),
        ("credit", "succeeded"),
        ("assets", "succeeded"),
    ]
    dossier = await build_dossier(session, DANIEL, UNDERWRITING_FEATURES)
    # Income and assets store figures the dossier can cite. (The DTI needs a loan scenario and the
    # credit score needs a bureau score; neither is in this case, and neither is the stage's job.)
    assert dossier.fact("income.candidate_monthly_income") is not None
    assert {f.ref.split(".")[0] for f in dossier.facts} >= {"income", "assets"}
    credit_run = await session.scalar(
        sa.select(AnalysisRun).where(
            AnalysisRun.case_id == DANIEL,
            AnalysisRun.feature == CREDIT,
            AnalysisRun.status == AnalysisStatus.SUCCEEDED,
        )
    )
    assert credit_run is not None
    # And a second pass finds everything fresh.
    again = await ensure_inputs(session_factory, DANIEL, None, settings(), labeller=FakeLabeller())
    assert again.ran == [] and again.fresh == ["income", "credit", "assets"]


async def test_relabelling_a_statement_line_makes_only_the_asset_analysis_stale(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await seed_all(session)
    await ensure_inputs(session_factory, DANIEL, None, settings(), labeller=FakeLabeller())
    await session.execute(
        sa.text(
            "UPDATE transactions SET updated_at = :t WHERE id = (SELECT t.id FROM transactions t "
            "JOIN documents d ON d.id = t.document_id WHERE d.case_id = :c LIMIT 1)"
        ),
        {"c": DANIEL, "t": LATER},
    )
    await session.flush()

    report = await ensure_inputs(session_factory, DANIEL, None, settings(), labeller=FakeLabeller())

    assert [(r["feature"], r["reason"]) for r in report.ran] == [
        ("assets", "stale: a statement line was relabelled after it ran")
    ]
    assert report.fresh == ["income", "credit"]


# --- the worker job ----------------------------------------------------------------------------


def with_auto_run(monkeypatch: pytest.MonkeyPatch) -> None:
    def config() -> Any:
        base = classic_config()
        return base.model_copy(update={"inputs": base.inputs.model_copy(update={"auto_run": True})})

    monkeypatch.setattr(jobs, "get_agents_config", config)


async def queued_job(session: AsyncSession, case: uuid.UUID) -> Job:
    job = Job(kind="underwriting_agents", case_id=case, status=JobStatus.QUEUED)
    session.add(job)
    await session.commit()
    return job


@pytest.mark.usefixtures("documents")
async def test_a_new_report_runs_the_missing_analyses_first_and_records_what_it_did(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    runners: Runners,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with_auto_run(monkeypatch)
    import app.agents.underwriting.run as underwriting

    given: dict[str, Any] = {}

    async def stub(*args: Any, **kwargs: Any) -> Any:
        given.update(kwargs)
        return SimpleNamespace(id=uuid.uuid4(), version=1)

    monkeypatch.setattr(underwriting, "run_underwriting", stub)
    job = await queued_job(session, DANIEL)

    await run_agents_job(session_factory, job.id, None, "underwriting", None)

    assert runners.order == ["income", "credit", "assets"]
    assert [r["feature"] for r in given["inputs"]["ran"]] == ["income", "credit", "assets"]
    await session.refresh(job)
    assert job.status == JobStatus.SUCCEEDED


@pytest.mark.usefixtures("documents")
async def test_a_re_run_of_one_agent_does_not_run_the_analyses(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    runners: Runners,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with_auto_run(monkeypatch)
    import app.agents.underwriting.run as underwriting

    given: dict[str, Any] = {}

    async def stub(*args: Any, **kwargs: Any) -> Any:
        given.update(kwargs)
        return SimpleNamespace(id=uuid.uuid4(), version=2)

    monkeypatch.setattr(underwriting, "run_underwriting", stub)
    await report_writer.start_run(session, DANIEL, AnalysisFeature.UNDERWRITING)  # to re-run
    job = await queued_job(session, DANIEL)

    await run_agents_job(session_factory, job.id, None, "underwriting", "critic")

    assert runners.calls == [] and given["inputs"] is None


async def test_a_case_with_no_document_read_fails_the_job_with_that_reason_and_writes_no_report(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    runners: Runners,
    monkeypatch: pytest.MonkeyPatch,
    case_id: uuid.UUID,
) -> None:
    from app.db.enums import ReportKind
    from app.services import reports

    with_auto_run(monkeypatch)
    job = await queued_job(session, case_id)

    await run_agents_job(session_factory, job.id, None, "underwriting", None)

    await session.refresh(job)
    assert (job.status, job.stage, job.error) == (JobStatus.FAILED, "inputs", NO_DOCUMENTS)
    assert runners.calls == []
    assert await reports.latest_report(session, case_id, ReportKind.UNDERWRITING) is None


async def test_the_job_starts_below_the_first_stage_of_the_graph(
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first progress the job shows is lower than the graph's first stage (0.25), so progress
    only ever goes up."""
    import app.agents.underwriting.run as underwriting

    job = await queued_job(session, DANIEL)
    seen: list[float] = []

    async def watching(*args: Any, **kwargs: Any) -> Any:
        async with session_factory() as other:
            row = await other.get(Job, job.id)
            assert row is not None
            seen.append(row.progress)
        return SimpleNamespace(id=uuid.uuid4(), version=1)

    monkeypatch.setattr(underwriting, "run_underwriting", watching)

    await run_agents_job(
        session_factory, job.id, None, "underwriting", None, config=classic_config()
    )

    assert seen and seen[0] < 0.1
