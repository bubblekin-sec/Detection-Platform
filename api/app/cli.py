"""Operator commands. Usage: uv run python -m app.cli <command>"""

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from app.config import Settings
from app.db import make_engine, make_session_factory
from app.demo import seed_demo
from app.models import Article, ArticleScore, DetectionRule, PipelineRun, ProfileVersion, Source
from app.detection.dedup import fingerprint
from app.pipeline.priority_report import priority_report
from app.pipeline.run import queue_run
from app.pipeline.scoring import score_articles
from app.profiles.huntable_keywords import load_huntable_priority
from app.profiles.seed import latest_version, seed_profiles
from app.workflows import LOCAL_IDENTITY, build_registry
from app.workflows import caps as workflow_caps
from app.workflows.seed import seed_definitions
from app.rules.duplicates import recompute_all
from app.rules.reference import best_match, load_reference_rules
from app.rules.sync import SyncRefused, sync_rules
from app.sources.fetch import build_fetcher
from app.sources.ingest import SourceFetchFailed, ingest_source
from app.sources.seed import seed_sources
from workflow_engine.export import ExportRefused, export_definitions
from workflow_engine.importing import ARCHIVED, BEHIND, NEW, REFUSED, UNCHANGED, UPDATE, ImportRefused, apply_import, plan_import
from workflow_engine.store import VersionConflict


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed-sources", help="Add Huntable seed sources that are missing. Never changes existing rows.")
    fetch = commands.add_parser("fetch", help="Fetch feeds now and store new articles.")
    target = fetch.add_mutually_exclusive_group(required=True)
    target.add_argument("--source", action="append", metavar="SLUG", help="Source slug (repeatable).")
    target.add_argument("--all-active", action="store_true", help="Every active source.")
    commands.add_parser("seed-demo", help="Replace the synthetic demo dataset (inactive demo- sources, their "
                        "articles, runs and rules) in this database. Touches nothing else.")
    commands.add_parser("seed-profiles", help="Add built-in profiles that are missing (detection). Never changes existing ones.")
    commands.add_parser("seed-workflows", help="Add built-in workflow skills and workflows that are missing. Never adds versions to existing ones.")
    queue = commands.add_parser(
        "queue-runs", help="Queue pipeline runs for the newest articles that have none yet. The worker executes them."
    )
    queue.add_argument("--profile", default="detection")
    queue.add_argument("--source", metavar="SLUG", help="Only articles from this source.")
    queue.add_argument("--limit", type=int, default=20, help="At most this many articles (default 20).")
    queue.add_argument("--min-priority", type=float, metavar="SCORE", help="Only articles with at least this priority score (highest first).")
    queue.add_argument("--retry-failed", action="store_true", help="Also re-queue articles whose runs all failed (they cost money again).")
    report = commands.add_parser(
        "priority-report", help="Score every stored article with the Huntable-seeded priority config; writes nothing."
    )
    report.add_argument("--drop", action="append", default=[], metavar="TERM", help="Also drop this term (repeatable).")
    rescore = commands.add_parser("score-articles", help="Store priority scores for the profile's latest version. Never queues runs.")
    rescore.add_argument("--profile", default="detection")
    rescore.add_argument("--missing", action="store_true", help="Only articles with no current score for that version (unscored, or scored by an older scorer).")
    commands.add_parser(
        "dedup-rules", help="Recompute which rules duplicate an earlier one (same log source, near-identical values)."
    )
    sync = commands.add_parser(
        "sync-rules", help="Write approved rules (Sigma, Defender KQL, provenance) into the rules folder. Never commits."
    )
    sync.add_argument("--dir", type=Path, help="Rules folder (default RULES_DIR, ../rules from api/). Must exist.")
    sync.add_argument("--without-notes", action="store_true", help="Leave reviewer notes out of .meta.json (e.g. for a public repo).")
    export = commands.add_parser(
        "export-workflows", help="Write the latest version of every skill and workflow into the workflows folder as "
                                 "JSON. Never commits.")
    export.add_argument("--dir", type=Path, help="Workflows folder (default WORKFLOWS_DIR, ../workflows from api/). "
                                                 "Must exist.")
    importing = commands.add_parser(
        "import-workflows", help="Say what loading the workflows folder into this library would change; --save does it, "
                                 "as new versions. Saves nothing if any file is refused.")
    importing.add_argument("slugs", nargs="*", metavar="SLUG", help="Only these skills and workflows (default: all).")
    importing.add_argument("--dir", type=Path, help="Workflows folder (default WORKFLOWS_DIR, ../workflows from api/).")
    importing.add_argument("--save", action="store_true", help="Save the new and changed ones. Their triggers go live.")
    crossref = commands.add_parser(
        "crossref-rules", help="Report the closest reference-ruleset rule for each platform rule. Writes nothing."
    )
    crossref.add_argument("--dir", type=Path, action="append", help="Reference folder (repeatable; default REFERENCE_RULE_DIRS).")
    crossref.add_argument("--status", choices=["pending_review", "approved", "rejected"], help="Only rules with this status.")
    crossref.add_argument("--json", action="store_true", help="Machine-readable output.")
    evaluate = commands.add_parser(
        "eval-coverage",
        help="Run the coverage judge's evaluation set through the worker (real model: costs money) and report agreement.")
    evaluate.add_argument("--case", action="append", metavar="ID", help="Only this case (repeatable).")
    evaluate.add_argument("--judge", choices=("fixed", "agent", "both"), default="fixed",
                          help="The fixed judge skill (default), the agent judge that may search the catalog itself, or "
                               "both, compared.")
    evaluate.add_argument("--run", type=int, action="append", metavar="RUN_ID",
                          help="Score an existing evaluation run instead of queueing one (twice: one of each judge, "
                               "compared).")
    evaluate.add_argument("--no-wait", action="store_true", help="Queue the run and exit; score it later with --run.")
    evaluate.add_argument("--timeout", type=int, default=1800, metavar="SECONDS", help="How long to wait for the worker (default 1800).")
    args = parser.parse_args(argv)

    settings = Settings()
    engine = make_engine(settings)
    exit_code = 0
    try:
        with make_session_factory(engine)() as session:
            if args.command == "seed-sources":
                result = seed_sources(session)
                print(f"Sources added: {result['added']}, already present: {result['existing']}")
                if result["skipped_user_owned"]:
                    print(f"Not added (slug used by a user source): {', '.join(result['skipped_user_owned'])}")
            elif args.command == "fetch":
                exit_code = _fetch(session, settings, args)
            elif args.command == "seed-demo":
                summary = seed_demo(session, datetime.now(UTC))
                print(f"Demo data: {summary.sources} inactive sources, {summary.articles} articles, {summary.runs} "
                      f"runs, {summary.rules} rules (replaced {summary.removed_articles} demo articles)")
            elif args.command == "seed-profiles":
                result = seed_profiles(session)
                print(f"Profiles added: {result['added']}, new versions: {result['upgraded']}, already current: {result['existing']}")
            elif args.command == "seed-workflows":
                registry = build_registry(make_session_factory(engine), settings)
                result = seed_definitions(session, registry, workflow_caps(settings), LOCAL_IDENTITY)
                print(f"Workflow definitions added: {', '.join(result['added']) or 'none'}; "
                      f"already present: {', '.join(result['existing']) or 'none'}")
                for problem in result["invalid"]:  # reported, not fatal: the migrate job gates the API and worker
                    print(f"Not added, no longer valid: {problem}", file=sys.stderr)
            elif args.command == "queue-runs":
                exit_code = _queue_runs(session, args)
            elif args.command == "score-articles":
                exit_code = _score_articles(session, args)
            elif args.command == "dedup-rules":
                print(f"Rules flagged as duplicates: {recompute_all(session)}")
            elif args.command == "sync-rules":
                exit_code = _sync_rules(session, args.dir or settings.rules_dir, settings.telemetry_inventory,
                                        include_notes=not args.without_notes)
            elif args.command == "export-workflows":
                exit_code = _export_workflows(session, args.dir or settings.workflows_dir)
            elif args.command == "import-workflows":
                exit_code = _import_workflows(session, args.dir or settings.workflows_dir, set(args.slugs) or None, args.save,
                                              build_registry(make_session_factory(engine), settings), workflow_caps(settings))
            elif args.command == "crossref-rules":
                exit_code = _crossref_rules(session, args.dir or settings.reference_folders, args.status, args.json)
            elif args.command == "eval-coverage":
                exit_code = _eval_coverage(make_session_factory(engine), settings, args)
            elif args.command == "priority-report":
                print(priority_report(session, load_huntable_priority(extra_dropped=set(args.drop))))
    finally:
        engine.dispose()
    return exit_code


def _eval_coverage(session_factory, settings: Settings, args) -> int:
    """Exit 1 when a run judged no case (it failed, was cancelled, timed out, or every judge call failed); agreement
    itself is reported, not gated."""
    import time

    from app.workflows.evaluation import format_comparison, format_evaluation, load_cases, queue_evaluation, score
    from workflow_engine import Invalid
    from workflow_engine.store import SkillMissing

    try:
        cases = load_cases(only=args.case)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    if args.run is None:
        judges = ["fixed", "agent"] if args.judge == "both" else [args.judge]
        with session_factory() as session:
            registry = build_registry(session_factory, settings)
            try:
                run_ids = queue_evaluation(session, registry, workflow_caps(settings), LOCAL_IDENTITY, cases,
                                           judges=tuple(judges))
            except (Invalid, SkillMissing) as problem:  # e.g. a judge skill not seeded: run `cli seed-workflows`
                details = "; ".join(problem.errors) if isinstance(problem, Invalid) else str(problem)
                print(f"Cannot queue the evaluation: {details}", file=sys.stderr)
                return 2
        for judge, run_id in zip(judges, run_ids, strict=True):
            label = "" if judge == "fixed" else " (agent judge)"
            print(f"Queued evaluation run {run_id}{label} over {len(cases)} cases. A worker runs it with the configured "
                  "model (`uv run python -m app.worker`); this costs money.")
        if args.no_wait:
            return 0
    else:
        if len(args.run) > 2:
            print("Give --run at most twice: one run of each judge.", file=sys.stderr)
            return 2
        run_ids = args.run
    deadline = time.monotonic() + args.timeout
    scored: dict[str, tuple] = {}
    seen: dict[str, int] = {}
    exit_code = 0
    for run_id in run_ids:
        finished = _finished_evaluation(session_factory, run_id, deadline, time.sleep)
        if isinstance(finished, int):
            return finished
        judge, report, status, error, tokens, behaviours = finished
        if judge in seen:
            print(f"Runs {seen[judge]} and {run_id} used the same judge; give one run of each.", file=sys.stderr)
            return 2
        seen[judge] = run_id
        if report is None:
            print(f"Run {run_id} {status} without a report: {error}", file=sys.stderr)
            exit_code = 1
            continue
        run_cases = cases
        if args.run is not None:  # score against the cases that run was given, found by their behaviour
            by_behaviour = {json.dumps(case.behaviour, sort_keys=True): case for case in load_cases()}
            keys = [json.dumps(behaviour, sort_keys=True) for behaviour in behaviours]
            if not all(key in by_behaviour for key in keys):
                print(f"The evaluation set has changed since run {run_id}; queue a new evaluation.", file=sys.stderr)
                return 2
            run_cases = [by_behaviour[key] for key in keys]
        evaluation = score(run_cases, report)
        if scored:
            print()
        print(format_evaluation(evaluation, run_id, tokens, judge=judge))
        scored[judge] = (evaluation, run_id, tokens)
        if evaluation.agreement is None:
            exit_code = 1
    if len(scored) == 2:
        print()
        print(format_comparison((scored["fixed"][0], scored["fixed"][2]), (scored["agent"][0], scored["agent"][2])))
    return exit_code


def _finished_evaluation(session_factory, run_id: int, deadline: float, sleep):
    """(judge, report, status, error, tokens, behaviours) once the evaluation run has finished, or an exit code."""
    import time

    from app.workflows.evaluation import EVAL_WORKFLOWS, JUDGE_OF
    from workflow_engine.store import FINISHED, Definition, DefinitionVersion, Run, step_results

    while True:
        with session_factory() as session:
            run = session.get(Run, run_id)
            if run is None:
                print(f"Run {run_id} not found.", file=sys.stderr)
                return 2
            slug = session.get(Definition, session.get(DefinitionVersion, run.workflow_version_id).definition_id).slug
            if slug not in JUDGE_OF:
                print(f"Run {run_id} is a run of '{slug}', not of {' or '.join(map(repr, EVAL_WORKFLOWS.values()))}.",
                      file=sys.stderr)
                return 2
            if run.status in FINISHED:
                report = next((s.output for s in step_results(session, run_id) if s.step_id == "report" and s.output), None)
                return JUDGE_OF[slug], report, run.status, run.error, run.tokens_used, (run.input or {}).get("behaviours", [])
        if time.monotonic() > deadline:
            print(f"Run {run_id} has not finished after the timeout. Is a worker running? Score it later with "
                  f"--run {run_id}.", file=sys.stderr)
            return 1
        sleep(5)


def _crossref_rules(session, folders: list[Path], status: str | None, as_json: bool) -> int:
    """Exit 2 when a reference folder is missing: "no overlap" must never come from reading nothing."""
    references = load_reference_rules(folders)
    missing = [path for path, reason in references.skipped if reason == "not a folder"]
    query = select(DetectionRule).order_by(DetectionRule.created_at, DetectionRule.run_id, DetectionRule.position)
    if status:
        query = query.where(DetectionRule.status == status)
    rows = []
    for rule in session.scalars(query):
        match = best_match(fingerprint(rule.sigma_yaml), rule.id, references)
        rows.append({"rule_id": rule.id, "title": rule.title, "status": rule.status,
                     "match": vars(match) if match else None})
    if as_json:
        print(json.dumps({"reference_rules": len(references.rules), "skipped": references.skipped, "rules": rows}, indent=2))
        return 2 if missing else 0
    print(f"{len(references.rules)} reference rules from {', '.join(str(folder) for folder in folders)}; "
          f"{sum(row['match'] is not None for row in rows)} of {len(rows)} platform rules have a close match.")
    for row in rows:
        if row["match"]:
            match = row["match"]
            print(f"  {row['title']} ({row['status']}) ~ {match['path']} \"{match['title']}\" ({match['similarity']:.0%})")
    for path, reason in references.skipped:
        print(f"  skipped {path}: {reason}", file=sys.stderr)
    return 2 if missing else 0


def _sync_rules(session, root: Path, inventory: frozenset[str], *, include_notes: bool) -> int:
    try:
        result = sync_rules(session, root, inventory, include_notes=include_notes)
    except SyncRefused as error:
        print(error, file=sys.stderr)
        return 2
    print(f"Rules folder {root.resolve()}: {len(result.written)} written, {result.unchanged} unchanged, "
          f"{len(result.removed)} removed.")
    for path in result.written:
        print(f"  wrote {path}")
    for path in result.removed:
        print(f"  removed {path}")
    for rule_id in result.left_out:
        print(f"  left out {rule_id}: no longer validates or lost its article reference")
    for conflict in result.conflicts:
        print(f"  CONFLICT {conflict}", file=sys.stderr)
    return 1 if result.conflicts else 0


def _export_workflows(session, root: Path) -> int:
    try:
        result = export_definitions(session, root)
    except ExportRefused as error:
        print(error, file=sys.stderr)
        return 2
    print(f"Workflows folder {root.resolve()}: {len(result.written)} written, {result.unchanged} unchanged, "
          f"{len(result.removed)} removed.")
    for path in result.written:
        print(f"  wrote {path}")
    for path in result.removed:
        print(f"  removed {path} (archived)")
    for conflict in result.conflicts:
        print(f"  CONFLICT {conflict}", file=sys.stderr)
    return 1 if result.conflicts else 0


def _import_workflows(session, root: Path, only: set[str] | None, save: bool, registry, caps) -> int:
    """Exit 1 when a file was refused or someone saved the same definition meanwhile, 2 when nothing could be read."""
    try:
        items = plan_import(session, root, registry, caps, only)
    except ImportRefused as error:
        print(error, file=sys.stderr)
        return 2
    for item in items:
        latest = item.current.version if item.current else None
        if item.status == REFUSED:
            print(f"  REFUSED {item.path}", file=sys.stderr)
            for error in item.errors:
                print(f"    {error}", file=sys.stderr)
        elif item.status == BEHIND:
            print(f"  behind  {item.path}: the same as v{item.same_as}; the library is at v{latest}, left alone")
        elif item.status == ARCHIVED:
            print(f"  archived {item.path}: archived in this library, left alone")
        elif item.status in (NEW, UPDATE):
            change = "new, v1" if item.current is None else (
                f"v{latest} (saved {item.current.created_at:%Y-%m-%d} by {item.current.author}) -> v{latest + 1}")
            trigger = getattr(item.definition, "trigger", None)
            live = f"; starts by itself ({trigger.type})" if trigger is not None and trigger.type != "manual" else ""
            print(f"  {item.status:<7} {item.path}: {change}{live}")
    counts = {status: sum(item.status == status for item in items) for status in (NEW, UPDATE, UNCHANGED, BEHIND, ARCHIVED, REFUSED)}
    print(f"Workflows folder {root.resolve()}: " + ", ".join(f"{count} {status}" for status, count in counts.items()) + ".")
    if counts[REFUSED]:
        print("Nothing was saved." if save else "Nothing would be saved until the refused files are corrected.", file=sys.stderr)
        return 1
    if not save:
        if counts[NEW] or counts[UPDATE]:
            print("Nothing was saved. Run again with --save to save the new and changed ones.")
        return 0
    try:
        saved = apply_import(session, items, LOCAL_IDENTITY, datetime.now(UTC))
    except VersionConflict as conflict:
        print(f"{conflict} Those before it were saved; run the import again for the rest.", file=sys.stderr)
        return 1
    print(f"Saved {len(saved)} version(s).")
    return 0


def _score_articles(session, args) -> int:
    version = latest_version(session, args.profile)
    if version is None or not version.definition.get("priority"):
        print(f"Profile '{args.profile}' is missing or has no priority scoring. Run seed-profiles first.", file=sys.stderr)
        return 2
    scored = score_articles(session, version, missing_only=args.missing)
    print(f"Scored {scored} article(s) for profile '{args.profile}' v{version.version}.")
    return 0


def _queue_runs(session, args) -> int:
    version = latest_version(session, args.profile)
    if version is None:
        print(f"Unknown profile '{args.profile}'. Run seed-profiles first.", file=sys.stderr)
        return 2
    if args.source and session.scalar(select(Source.id).where(Source.slug == args.source)) is None:
        print(f"Unknown source slug: {args.source}", file=sys.stderr)
        return 2
    # Articles never run under ANY version of this profile (a new version, e.g. v2 adding priority, must not re-pay for
    # articles already processed). With --retry-failed, articles whose runs all failed are eligible again.
    already_run = (
        select(PipelineRun.article_id)
        .join(ProfileVersion, ProfileVersion.id == PipelineRun.profile_version_id)
        .where(ProfileVersion.profile_id == version.profile_id)
    )
    if args.retry_failed:
        already_run = already_run.where(PipelineRun.status != "failed")
    query = select(Article.id).where(Article.id.not_in(already_run))
    if args.source:
        query = query.join(Source).where(Source.slug == args.source)
    if args.min_priority is not None:
        query = query.join(ArticleScore, (ArticleScore.article_id == Article.id) & (ArticleScore.profile_version_id == version.id))
        query = query.where(ArticleScore.score >= args.min_priority).order_by(ArticleScore.score.desc(), Article.id)
    else:
        query = query.order_by(Article.published_at.desc().nulls_last(), Article.id.desc())
    query = query.limit(max(1, args.limit))
    article_ids = list(session.scalars(query))
    for article_id in article_ids:
        queue_run(session, article_id, version, trigger="batch")
    print(f"Queued {len(article_ids)} run(s) for profile '{args.profile}' v{version.version}. Start the worker to process them.")
    return 0


def _fetch(session, settings: Settings, args) -> int:
    query = select(Source).order_by(Source.slug)
    query = query.where(Source.active) if args.all_active else query.where(Source.slug.in_(args.source))
    sources = list(session.scalars(query))
    session.expunge_all()  # ingest ends transactions between phases; keep these plain objects usable
    missing = set(args.source or []) - {source.slug for source in sources}
    if missing:
        print(f"Unknown source slug(s): {', '.join(sorted(missing))}", file=sys.stderr)
        return 2
    fetcher = build_fetcher(settings)
    failures = 0
    try:
        try:  # new-article triggers are extra: a registry problem (say a missing catalog file) never stops a fetch
            registry = build_registry(make_session_factory(session.get_bind()), settings)
        except Exception as error:
            registry = None
            print(f"Workflow triggers are off for this fetch ({type(error).__name__}): {error}", file=sys.stderr)
        for source in sources:
            if not source.rss_url:
                print(f"{source.slug:32} skipped: no RSS feed")
                continue
            try:
                result = ingest_source(session, source, fetcher, settings=settings, workflow_registry=registry)
            except SourceFetchFailed as error:
                failures += 1
                print(f"{source.slug:32} FAILED: {error}")
                continue
            except Exception as error:  # keep going: one broken source must not stop --all-active
                session.rollback()
                failures += 1
                print(f"{source.slug:32} ERROR ({type(error).__name__}): {error}")
                continue
            print(
                f"{source.slug:32} new={result.new} duplicates={result.duplicates} too_short={result.too_short} "
                f"filtered={result.filtered} scored={result.scored} auto_queued={result.auto_queued} deferred={result.deferred} "
                f"workflow_runs={result.workflow_runs}"
            )
    finally:
        fetcher.close()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
