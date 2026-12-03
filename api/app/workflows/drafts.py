"""Drafting rules for coverage gaps: the tools a workflow uses and the sink that puts a draft in front of reviewers.

A coverage workflow writes Sigma for each behaviour the report says is `partially_covered` or `not_covered` (a skill,
`draft-sigma-rule`), checks it (`validate_sigma`), and hands it to `draft_sigma_rule`, which applies the platform's
metadata (id, status, date, the article as reference, the behaviour's ATT&CK ids as `attack.tNNNN` tags) and submits
it to a `DraftSink`. `find_draft` comes first and gates the rest: a re-run executes every step after the one it retried,
and without it each re-run would pay a model to redraft every gap. `convert_to_kql` is there for workflows that want the
Defender XDR query on its own.

`DraftSink` is this host's seam, not the engine's: drafting needs pySigma, which the engine never imports. Here the
sink is the review queue (`ReviewQueueSink`: a `pending_review` rule linked to its workflow run and behaviour). The
enterprise implements its own, sending drafts wherever it reviews new rules. A sink must never approve, write the
rules folder or push anywhere (workflows read and propose), and must be idempotent on the draft's key: a re-run that
executes the drafting step again gets the rule it drafted the first time. The key is the first run of the re-run chain
the article and the behaviour's index in the report, so one chain drafts at most one rule per behaviour of an
article.

The engine escapes "&" and "<" in what a skill reads, and a model may copy the escapes into the rule it writes;
`_check` undoes them before validating, as the pipeline does for its drafts.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.detection.kql import to_defender_xdr_kql
from app.detection.kql_schema import check_kql
from app.detection.lint import lint_kql
from app.detection.rules import validate_draft
from app.detection.sigma import parse_sigma
from app.models import Article, DetectionRule
from app.pipeline.rule_generation import converted_query, rule_level, sigma_digest
from app.rules.duplicates import mark_duplicates
from workflow_engine import ToolContext, ToolError, ToolRegistry
from workflow_engine.attack import AttackCatalog
from workflow_engine.quotes import unescape_markup
from workflow_engine.store import Run

GAPS = ("partially_covered", "not_covered")
PLACEHOLDER_URL = "https://example.invalid/article"  # validation only: the saved rule references its real article
MAX_SIGMA = 64 * 1024


# ---------- The sink ----------

@dataclass(frozen=True)
class RuleDraft:
    key: str  # idempotency key: draft_key(first run of the re-run chain, article, behaviour index)
    rule_id: str  # the Sigma id in `sigma_yaml`; ignored when the key was submitted before
    workflow_run_id: int
    article_id: int
    behaviour: dict[str, Any]  # index, summary, quote, techniques, platform, verdict, reason
    title: str
    sigma_yaml: str  # finalized and validated
    rationale: str | None
    level: str | None
    group: dict[str, str]  # {"platform": ..., "telemetry_category": ...}, as pipeline rules are grouped


@dataclass(frozen=True)
class DraftReceipt:
    rule_id: str
    title: str
    created: bool  # False: this key was submitted before, and nothing was written
    duplicate_of: str | None  # an earlier rule it nearly repeats
    kql_status: str | None  # "ok" or "failed" for the converted Defender XDR query, when the sink makes one


class DraftSink(Protocol):
    def submit(self, draft: RuleDraft) -> DraftReceipt:
        """Put the draft in front of reviewers, pending. Idempotent on `draft.key`. Never approves, writes rule files
        or pushes."""

    def find(self, key: str) -> DraftReceipt | None:
        """The receipt for a key submitted before, or None."""


def draft_key(origin_run_id: int, article_id: int, behaviour_index: int) -> str:
    return f"wf:{origin_run_id}:{article_id}:{behaviour_index}"


class ReviewQueueSink:
    """This platform's sink: a `pending_review` rule in Review, with its converted Defender XDR query, flagged when it
    nearly duplicates an earlier rule."""

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def find(self, key: str) -> DraftReceipt | None:
        with self.session_factory() as session:
            existing = _by_key(session, key)
            return None if existing is None else _receipt(existing, created=False)

    def submit(self, draft: RuleDraft) -> DraftReceipt:
        with self.session_factory() as session:
            existing = _by_key(session, draft.key)
            if existing is not None:
                return _receipt(existing, created=False)
            parsed = parse_sigma(draft.sigma_yaml)
            if parsed.rule is None:  # the tool validated it; a sink still never stores what doesn't parse
                raise ToolError("The draft is not valid Sigma: " + "; ".join(parsed.errors))
            rule = DetectionRule(
                id=draft.rule_id, run_id=None, workflow_run_id=draft.workflow_run_id, behaviour=draft.behaviour,
                draft_key=draft.key, article_id=draft.article_id, position=draft.behaviour.get("index", 0),
                group_key=draft.group, observable_ids=[], title=draft.title, level=draft.level,
                sigma_yaml=draft.sigma_yaml, sigma_hash=sigma_digest(draft.sigma_yaml), rationale=draft.rationale,
                status="pending_review",
            )
            rule.queries = [converted_query(parsed.rule, draft.sigma_yaml, rule.sigma_hash)]
            mark_duplicates(session, [rule])  # flags, never drops
            session.add(rule)
            try:
                session.commit()
            except IntegrityError:  # the same key, submitted at the same moment by another worker
                session.rollback()
                existing = _by_key(session, draft.key)
                if existing is None:
                    raise
                return _receipt(existing, created=False)
            return _receipt(rule, created=True)


def _by_key(session: Session, key: str) -> DetectionRule | None:
    return session.scalars(select(DetectionRule).where(DetectionRule.draft_key == key)).first()


def _receipt(rule: DetectionRule, *, created: bool) -> DraftReceipt:
    converted = next((query for query in rule.queries if query.origin == "converted"), None)
    return DraftReceipt(rule_id=rule.id, title=rule.title, created=created, duplicate_of=rule.duplicate_of,
                        kql_status=converted.status if converted else None)


def origin_run(session: Session, run_id: int) -> int:
    """The first run of a re-run chain: drafts are keyed by it, so every re-run finds the drafts already made."""
    seen = set()
    while run_id not in seen:
        seen.add(run_id)
        source = session.scalar(select(Run.rerun_of).where(Run.id == run_id))
        if source is None:
            return run_id
        run_id = source
    return run_id


# ---------- The tools ----------

class SigmaText(BaseModel):
    # Optional: the step that wrote it may have been skipped by a `when`.
    sigma_yaml: str | None = Field(default=None, max_length=MAX_SIGMA)


class Logsource(BaseModel):
    category: str | None
    product: str | None
    service: str | None


class SigmaCheck(BaseModel):
    valid: bool
    errors: list[str]
    title: str | None
    logsource: Logsource | None


class KqlConversion(BaseModel):
    kql: str | None
    error: str | None  # why the rule has no Defender XDR conversion, or why it isn't valid Sigma
    warnings: list[str]  # lint findings on the converted query
    tables: list[str]  # the Defender XDR tables it reads


class Behaviour(BaseModel):
    """A behaviour as the coverage report gives it; other report fields are ignored."""

    model_config = ConfigDict(extra="ignore")

    index: int
    summary: str
    quote: str
    techniques: list[str]
    platform: str | None = None
    verdict: str
    reason: str | None = None


class SigmaDraft(BaseModel):
    """The `draft-sigma-rule` skill's output."""

    model_config = ConfigDict(extra="ignore")

    title: str
    sigma_yaml: str = Field(max_length=MAX_SIGMA)
    rationale: str | None = None


class FindDraftInput(BaseModel):
    article_id: int = Field(ge=1)
    behaviour: Behaviour


class FindDraftOutput(BaseModel):
    needed: bool  # a gap with no rule drafted for it yet in this run chain: draft one
    rule_id: str | None  # the rule drafted for it earlier in the chain


class DraftRuleInput(BaseModel):
    article_id: int = Field(ge=1)
    behaviour: Behaviour
    draft: SigmaDraft | None = None  # the first draft
    repaired: SigmaDraft | None = None  # a corrected draft, used instead when present


class DraftRuleOutput(BaseModel):
    outcome: Literal["drafted", "already_drafted", "invalid"]
    rule_id: str | None
    title: str | None
    errors: list[str]  # why an invalid draft was not saved
    kql_status: str | None
    duplicate_of: str | None


def _check(sigma_yaml: str | None, *, rule_id: str | None = None, url: str = PLACEHOLDER_URL, techniques=None):
    if sigma_yaml is None:
        raise ToolError("No Sigma was given (the step that writes it was skipped or failed).")
    return validate_draft(unescape_markup(sigma_yaml), rule_id=rule_id or str(uuid.uuid4()), reference_url=url,
                          today=datetime.now(UTC).date(), techniques=techniques)


def register_draft_tools(
    registry: ToolRegistry, session_factory: sessionmaker[Session], sink: DraftSink, attack: AttackCatalog,
) -> None:
    @registry.tool(
        name="validate_sigma",
        description="Check one Sigma rule the way a drafted rule is checked before it is saved: valid YAML, one "
                    "document, a known log source and a valid detection. Returns the errors to repair.",
        input_model=SigmaText, output_model=SigmaCheck, for_agents=True,
    )
    def validate_sigma(given: SigmaText, context: ToolContext) -> SigmaCheck:
        _, parsed, errors = _check(given.sigma_yaml)
        if parsed is None:
            return SigmaCheck(valid=False, errors=errors, title=None, logsource=None)
        source = parsed.logsource
        return SigmaCheck(valid=True, errors=[], title=parsed.title,
                          logsource=Logsource(category=source.category, product=source.product, service=source.service))

    @registry.tool(
        name="convert_to_kql",
        description="Convert one Sigma rule to a Microsoft Defender XDR advanced hunting query (pySigma), with lint "
                    "warnings and the tables it reads. Calls no model.",
        input_model=SigmaText, output_model=KqlConversion, for_agents=True,
    )
    def convert_to_kql(given: SigmaText, context: ToolContext) -> KqlConversion:
        sigma, parsed, errors = _check(given.sigma_yaml)
        if parsed is None:
            return KqlConversion(kql=None, error="Not valid Sigma: " + "; ".join(errors), warnings=[], tables=[])
        converted = to_defender_xdr_kql(parsed)
        if not converted.kql:
            return KqlConversion(kql=None, error=converted.error, warnings=[], tables=[])
        return KqlConversion(kql=converted.kql, error=None, warnings=lint_kql(converted.kql, sigma_yaml=sigma),
                             tables=check_kql(converted.kql).tables)

    @registry.tool(
        name="find_draft",
        description="Whether a coverage report behaviour still needs a drafted rule: true for a partially_covered or "
                    "not_covered behaviour this run (or the run it re-runs) has not drafted a rule for yet. Gate the "
                    "drafting steps on `needed`, so a re-run never pays to draft the same gap twice. Calls no model.",
        input_model=FindDraftInput, output_model=FindDraftOutput,
    )
    def find_draft(given: FindDraftInput, context: ToolContext) -> FindDraftOutput:
        if given.behaviour.verdict not in GAPS:
            return FindDraftOutput(needed=False, rule_id=None)
        with session_factory() as session:
            origin = origin_run(session, context.run_id)
        receipt = sink.find(draft_key(origin, given.article_id, given.behaviour.index))
        return FindDraftOutput(needed=receipt is None, rule_id=receipt.rule_id if receipt else None)

    @registry.tool(
        name="draft_sigma_rule",
        description="Save a drafted Sigma rule for a coverage gap (a partially_covered or not_covered behaviour) for "
                    "review, pending: never approved. Sets the rule's id, status, date, the article as reference and the "
                    "behaviour's ATT&CK techniques as attack tags. An invalid draft is reported, not saved. Calling it "
                    "again for the same behaviour in a re-run returns the rule saved the first time.",
        input_model=DraftRuleInput, output_model=DraftRuleOutput,
    )
    def draft_sigma_rule(given: DraftRuleInput, context: ToolContext) -> DraftRuleOutput:
        behaviour = given.behaviour
        if behaviour.verdict not in GAPS:
            raise ToolError(f"Behaviour {behaviour.index} is {behaviour.verdict}: rules are drafted only for "
                            "partially_covered and not_covered behaviours.")
        draft = given.repaired or given.draft
        if draft is None:
            raise ToolError("No draft was given (the step that writes it was skipped or failed).")
        with session_factory() as session:
            article = session.get(Article, given.article_id)
            if article is None:
                raise ToolError(f"Article {given.article_id} not found.")
            url, origin = article.url, origin_run(session, context.run_id)
        key = draft_key(origin, given.article_id, behaviour.index)
        earlier = sink.find(key)  # drafted already in this chain: keep that rule, whatever this draft says
        if earlier is not None:
            return DraftRuleOutput(outcome="already_drafted", rule_id=earlier.rule_id, title=earlier.title, errors=[],
                                   kql_status=earlier.kql_status, duplicate_of=earlier.duplicate_of)
        # revoked ids come back as their successor
        techniques = [check.id for check in map(attack.check, behaviour.techniques) if check.status == "active"]
        rule_id = str(uuid.uuid4())
        sigma, parsed, errors = _check(draft.sigma_yaml, rule_id=rule_id, url=url, techniques=techniques)
        if parsed is None:
            return DraftRuleOutput(outcome="invalid", rule_id=None, title=draft.title, errors=errors, kql_status=None,
                                   duplicate_of=None)
        source = parsed.logsource
        receipt = sink.submit(RuleDraft(
            key=key, rule_id=rule_id, workflow_run_id=context.run_id,
            article_id=given.article_id, behaviour=behaviour.model_dump(), title=parsed.title or draft.title,
            sigma_yaml=sigma, rationale=draft.rationale, level=rule_level(parsed),
            group={"platform": source.product or behaviour.platform or "any",
                   "telemetry_category": source.category or source.service or "other"},
        ))
        return DraftRuleOutput(outcome="drafted" if receipt.created else "already_drafted", rule_id=receipt.rule_id,
                               title=receipt.title, errors=[], kql_status=receipt.kql_status,
                               duplicate_of=receipt.duplicate_of)
