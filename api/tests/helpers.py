"""Small builders shared by tests that need rows from another part of the schema."""

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from workflow_engine.store import Definition, DefinitionVersion, Run


def coverage_run(session: Session, article_id: int, *, status: str = "succeeded", rerun_of: int | None = None) -> int:
    """A wf_runs row of a minimal workflow, standing in for a coverage run that drafted rules. Returns its id."""
    now = datetime.now(UTC)
    definition = session.query(Definition).filter_by(kind="workflow", slug="coverage-stub").one_or_none()
    if definition is None:
        definition = Definition(kind="workflow", slug="coverage-stub", name="Coverage stub", created_at=now)
        session.add(definition)
        session.flush()
        session.add(DefinitionVersion(definition_id=definition.id, version=1, document={}, author="test", created_at=now))
        session.flush()
    version = session.query(DefinitionVersion).filter_by(definition_id=definition.id).one()
    run = Run(workflow_version_id=version.id, input={"article_id": article_id}, skill_versions={}, status=status,
              started_by="test", queued_at=now, token_budget=1000, tokens_used=0, cancel_requested=False, rerun_of=rerun_of)
    session.add(run)
    session.commit()
    return run.id
