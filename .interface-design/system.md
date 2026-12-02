# Interface patterns

Patterns adopted for more than one screen. Tokens and components live in `ui/src/index.css`.

- **Stage strip** (`ui/src/ArticleReader.tsx`, `.stage-strip`): the pipeline's stages as `aria-current` links above
  per-stage views, each showing its outcome as text (score, count, Not run, Failed). State is never shown by colour
  alone. The view lives in the URL (`?view=`).
- **Review by article** (`ui/src/ReviewPage.tsx`, `.queue-row`): a compact row per article (score badge, title and
  source, relevance, rule counts with the selected status bold). Rows open the article on its Rules view; reviewing
  happens there with `ReviewItem`, the same component the by-rule list uses.
- **Verdict badge** (`ui/src/badges.tsx` `VerdictBadge`, `.verdict-badge`): a coverage verdict as words, with a glyph
  (●, ◐, ○; none for Not assessed) and colour as second cues. Covered uses the `tag-user` tokens, Partly covered the
  amber `--partial` tokens, Not covered the danger tokens, Not assessed a dashed outline.
- **Run page** (`ui/src/workflows/CoverageRunPage.tsx`): a workflow run at `/workflow-runs/:id`. A back link to its
  subject, a meta line (workflow version, run, status in words, duration, tokens of budget, "Re-run of #N"), worker
  banners shared with detection runs (`WorkerBanners`), one outcome banner with the next action (Retry failed steps,
  Resume), then the result. The steps list is expanded while there is no result, and folded into "Run details"
  after.
- **Gap-first grouped list** (`.verdict-group`, `.behaviour-row`): items grouped by verdict, gaps first (Not covered,
  Partly covered, Not assessed, Covered), with counts in the group headings and in a tally whose counts link to the
  groups. Rows keep source order inside a group; Details opens the evidence.
- **Coverage line** (`ui/src/workflows/CoverageLine.tsx`, `.coverage-line`): one quiet row on the article page with
  the latest check's counts or progress, Open, and Check again. Check again is hidden while a check runs.
