import { useEffect, useRef, useState, type MouseEvent } from 'react'

import { getReviewRequestCounts, getRuleCounts } from './api'
import { ArticleReader } from './ArticleReader'
import { ArticlesPage } from './ArticlesPage'
import { DashboardPage } from './DashboardPage'
import { ReviewPage } from './ReviewPage'
import { parseReaderView } from './readerView'
import { followLink, mayLeave, normalize, route } from './routes'
import { SourcesPage } from './SourcesPage'
import { parseCoverageView } from './workflows/coverage'
import { CoverageRunPage } from './workflows/CoverageRunPage'
import { RunsPage } from './workflows/RunsPage'
import { AssistantPage } from './workflows/AssistantPage'
import { ToolPage } from './workflows/ToolPage'
import { ToolRequestPage } from './workflows/ToolRequestPage'
import { DefinitionEditor } from './workflows/DefinitionEditor'
import { DefinitionPage, type Notice } from './workflows/DefinitionPage'
import { LibraryPage } from './workflows/LibraryPage'
import { DataQueryEditor } from './workflows/DataQueryEditor'
import { DataQueryPage } from './workflows/DataQueryPage'
import { HuntingQueryEditor } from './workflows/HuntingQueryEditor'
import { HuntingQueryPage } from './workflows/HuntingQueryPage'

interface Location {
  path: string
  search: string
}

function current(): Location {
  return { path: normalize(window.location.pathname), search: window.location.search }
}

/** Minimal history-based routing (path + query string); swap for a router library if routes nest. */
// `stays`: the page stays mounted (the editor switching between its views), so an unsaved edit isn't left.
type Navigate = (href: string, options?: { keepScroll?: boolean; replace?: boolean; stays?: boolean }) => void

function shownHref(): string {
  return window.location.pathname + window.location.search
}

function useLocation(): [Location, Navigate] {
  const [location, setLocation] = useState<Location>(current)
  const shown = useRef(shownHref())
  useEffect(() => {
    const onPop = () => {
      // Back or Forward has already changed the URL: put the page's own back if the user keeps an unsaved edit.
      if (shownHref() !== shown.current && !mayLeave()) {
        window.history.pushState(null, '', shown.current)
        return
      }
      shown.current = shownHref()
      setLocation(current())
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])
  function navigate(href: string, options: { keepScroll?: boolean; replace?: boolean; stays?: boolean } = {}) {
    if (!options.stays && !mayLeave()) return // e.g. an unsaved edit the user chose to keep
    if (options.replace) window.history.replaceState(null, '', href)
    else window.history.pushState(null, '', href)
    shown.current = shownHref()
    setLocation(current())
    if (!options.keepScroll) window.scrollTo(0, 0)
  }
  return [location, navigate]
}

const NAV = [
  { href: '/', label: 'Dashboard', pages: ['dashboard'] },
  { href: '/articles', label: 'Articles', pages: ['articles', 'article'] },
  { href: '/review', label: 'Review', pages: ['review'] },
  { href: '/library', label: 'Library', pages: ['library', 'definition', 'definition-edit', 'definition-new', 'assistant', 'tool-request', 'tool', 'data-query', 'data-query-edit', 'data-query-new', 'hunting-query', 'hunting-query-edit', 'hunting-query-new'] },
  { href: '/workflow-runs', label: 'Runs', pages: ['workflow-runs', 'workflow-run'] },
  { href: '/sources', label: 'Sources', pages: ['sources'] },
]

/** The query without `?view=` and `?run=`: switching the editor's view, or following a run started in it, keeps the
 * editor (and its unsaved edit) mounted. */
function withoutView(search: string): string {
  const query = new URLSearchParams(search)
  query.delete('view')
  query.delete('run')
  return query.toString()
}

export function App() {
  const [location, navigate] = useLocation()
  const page = route(location.path)
  const [pending, setPending] = useState<number | null>(null)
  const [rulesChanged, setRulesChanged] = useState(0)
  const [decisions, setDecisions] = useState<number | null>(null) // review requests waiting: the Runs tab's count
  const [decided, setDecided] = useState(0)
  // Where an article page's back link goes: the article list view (sort, filters, page) or the review queue the
  // user came from. Opening an article from the dashboard goes back to the article list.
  const [returnTo, setReturnTo] = useState({ label: 'All articles', href: '/articles' })
  const [articlesHref, setArticlesHref] = useState('/articles')
  const here =
    page.page === 'articles'
      ? { label: 'All articles', href: `/articles${location.search}` }
      : page.page === 'review'
        ? { label: 'Review queue', href: `/review${location.search}` }
        : page.page === 'dashboard'
          ? { label: 'All articles', href: articlesHref }
          : null
  if (here && (here.href !== returnTo.href || here.label !== returnTo.label)) {
    setReturnTo(here)
    if (page.page === 'articles') setArticlesHref(here.href)
  }
  const fromReview = returnTo.href.startsWith('/review')
  // A run page's back link: the Runs list (with its filters) when that is where the run was opened from.
  const [runsBack, setRunsBack] = useState<string | null>(null)
  const runsHere = page.page === 'workflow-runs' ? `/workflow-runs${location.search}` : page.page === 'workflow-run' ? runsBack : null
  if (runsHere !== runsBack) setRunsBack(runsHere)
  // A saved definition's "Saved as version N" note, shown once on the page the editor goes to.
  const [notice, setNotice] = useState<{ path: string; notice: Notice; carried?: string } | null>(null)
  if (notice && notice.path !== location.path) setNotice(null)

  // Refresh the review badge when the page changes or a rule is reviewed (cheap: one count query).
  useEffect(() => {
    let current = true // a slow earlier response must not overwrite a newer count
    getRuleCounts()
      .then((counts) => current && setPending(counts.pending_review))
      .catch(() => current && setPending(null))
    return () => {
      current = false
    }
  }, [location.path, rulesChanged])
  // The same for decisions workflows asked for, refreshed when one is made.
  useEffect(() => {
    let current = true
    getReviewRequestCounts()
      .then((counts) => current && setDecisions(counts.waiting))
      .catch(() => current && setDecisions(null))
    return () => {
      current = false
    }
  }, [location.path, decided])

  function follow(event: MouseEvent<HTMLAnchorElement>, href: string) {
    followLink(event, () => navigate(href))
  }

  return (
    <div className="shell">
      <aside className="sidebar">
        <a className="brand" href="/" onClick={(event) => follow(event, '/')}>
          <span className="brand-mark" aria-hidden="true">◆</span> Detection Platform
        </a>
        <nav aria-label="Main">
          {NAV.map((item) => {
            const isReview = item.label === 'Review' && pending !== null && pending > 0
            const isRuns = item.label === 'Runs' && decisions !== null && decisions > 0
            const runsLabel = isRuns ? `Runs, ${decisions === 1 ? '1 decision' : `${decisions} decisions`} waiting` : undefined
            return (
              <a
                key={item.href}
                href={item.href}
                aria-current={item.pages.includes(page.page) ? 'page' : undefined}
                aria-label={isReview ? `Review, ${pending} pending` : runsLabel}
                title={runsLabel}
                onClick={(event) => follow(event, item.href)}
              >
                <span>{item.label}</span>
                {(isReview || isRuns) && (
                  <span className="nav-count" aria-hidden="true">
                    {isReview ? pending : decisions}
                  </span>
                )}
              </a>
            )
          })}
        </nav>
      </aside>
      <main>
        {page.page === 'dashboard' && (
          <DashboardPage onOpenArticle={(id) => navigate(`/articles/${id}`)} onNavigate={navigate} />
        )}
        {page.page === 'sources' && <SourcesPage />}
        {page.page === 'articles' && (
          <ArticlesPage
            search={location.search}
            onOpen={(id) => navigate(`/articles/${id}`)}
            onQueryChange={(search) => navigate(`/articles${search}`)}
          />
        )}
        {/* key: a different article remounts the reader, so the previous one never shows under the new URL */}
        {page.page === 'article' && (
          <ArticleReader
            key={page.id}
            id={page.id}
            view={parseReaderView(location.search)}
            // switching between the text views keeps the reader's place in the article
            onViewChange={(view) => navigate(`/articles/${page.id}?view=${view}`, { keepScroll: view !== 'rules' })}
            backLabel={returnTo.label}
            onBack={() => navigate(returnTo.href)}
            onOpenArticle={(id) => navigate(`/articles/${id}`)}
            onOpenNext={fromReview ? (id) => navigate(`/articles/${id}?view=rules`) : undefined}
            onRulesChanged={() => setRulesChanged((count) => count + 1)}
            onOpenRun={(runId) => navigate(`/workflow-runs/${runId}`)}
          />
        )}
        {/* key: a different run remounts the page, so the previous run never shows under the new URL */}
        {page.page === 'workflow-runs' && <RunsPage search={location.search} onNavigate={navigate} waiting={decisions} />}
        {page.page === 'workflow-run' && (
          <CoverageRunPage
            key={page.id}
            id={page.id}
            back={runsBack ? { label: 'Workflow runs', href: runsBack } : undefined}
            view={parseCoverageView(location.search)}
            onViewChange={(view) =>
              navigate(`/workflow-runs/${page.id}${view === 'technique' ? '?by=technique' : ''}`, { keepScroll: true })
            }
            onOpenArticle={(articleId, view) => navigate(`/articles/${articleId}${view ? `?view=${view}` : ''}`)}
            onOpenRun={(runId) => navigate(`/workflow-runs/${runId}`)}
            onNavigate={navigate}
            onDecided={() => setDecided((count) => count + 1)}
          />
        )}
        {page.page === 'review' && (
          <ReviewPage
            search={location.search}
            onQueryChange={(search) => navigate(`/review${search}`)}
            onOpenArticle={(id, view) => navigate(`/articles/${id}${view ? `?view=${view}` : ''}`)}
            onOpenRun={(runId) => navigate(`/workflow-runs/${runId}`)}
            onRulesChanged={() => setRulesChanged((count) => count + 1)}
          />
        )}
        {page.page === 'library' && (
          <LibraryPage key={new URLSearchParams(location.search).has('archived') ? 'archived' : 'in-use'} search={location.search} onQueryChange={(search) => navigate(`/library${search}`, { keepScroll: true, replace: true })} onNavigate={navigate} />
        )}
        {page.page === 'assistant' && <AssistantPage onNavigate={navigate} />}
        {page.page === 'tool-request' && <ToolRequestPage key={page.id} id={page.id} onNavigate={navigate} />}
        {page.page === 'tool' && (
          <ToolPage key={page.name} name={page.name} onNavigate={navigate} onRedirect={(href) => navigate(href, { replace: true })} />
        )}
        {page.page === 'definition' && (
          <DefinitionPage
            key={`${page.kind}/${page.slug}/${page.version}`}
            kind={page.kind}
            slug={page.slug}
            version={page.version}
            search={location.search}
            notice={notice?.notice}
            onNavigate={navigate}
            onOpenRun={(runId) => navigate(`/workflow-runs/${runId}`)}
          />
        )}
        {(page.page === 'definition-edit' || page.page === 'definition-new') && (
          <DefinitionEditor
            key={location.path + withoutView(location.search)}
            kind={page.kind}
            slug={page.page === 'definition-edit' ? page.slug : null}
            from={Number(new URLSearchParams(location.search).get('from')) || null}
            draft={Number(new URLSearchParams(location.search).get('draft')) || null}
            view={new URLSearchParams(location.search).get('view') === 'json' ? 'json' : 'canvas'}
            onViewChange={(view) => {
              const query = new URLSearchParams(location.search)
              if (view === 'canvas') query.delete('view')
              else query.set('view', view)
              const search = query.toString()
              navigate(`${location.path}${search ? `?${search}` : ''}`, { replace: true, keepScroll: true, stays: true })
            }}
            onSaved={(href, saved) => {
              setNotice({ path: href, notice: saved })
              navigate(href)
            }}
            onReplace={(href, saved, carried) => {
              setNotice({ path: href.split('?')[0], notice: saved, carried })
              navigate(href, { replace: true })
            }}
            run={Number(new URLSearchParams(location.search).get('run')) || null}
            onRunChange={(run) => {
              const query = new URLSearchParams(window.location.search) // as it is now, not when Run was pressed
              query.set('run', String(run))
              navigate(`${location.path}?${query}`, { replace: true, keepScroll: true, stays: true })
            }}
            notice={notice?.notice ?? null}
            carried={notice?.carried ?? null}
            onCancel={navigate}
            onRedirect={(href) => navigate(href, { replace: true })}
          />
        )}
        {page.page === 'data-query' && (
          <DataQueryPage
            key={`${page.name}/${page.version}`}
            name={page.name}
            version={page.version}
            search={location.search}
            notice={notice?.notice}
            onNavigate={navigate}
          />
        )}
        {page.page === 'hunting-query' && (
          <HuntingQueryPage
            key={`${page.name}/${page.version}`}
            name={page.name}
            version={page.version}
            search={location.search}
            notice={notice?.notice}
            onNavigate={navigate}
          />
        )}
        {(page.page === 'hunting-query-edit' || page.page === 'hunting-query-new') && (
          <HuntingQueryEditor
            key={location.path + location.search}
            name={page.page === 'hunting-query-edit' ? page.name : null}
            from={Number(new URLSearchParams(location.search).get('from')) || null}
            draft={Number(new URLSearchParams(location.search).get('draft')) || null}
            onSaved={(href, saved) => {
              setNotice({ path: href, notice: saved })
              navigate(href)
            }}
            onCancel={navigate}
            onNavigate={navigate}
            onRedirect={(href) => navigate(href, { replace: true })}
          />
        )}
        {(page.page === 'data-query-edit' || page.page === 'data-query-new') && (
          <DataQueryEditor
            key={location.path + location.search}
            name={page.page === 'data-query-edit' ? page.name : null}
            from={Number(new URLSearchParams(location.search).get('from')) || null}
            draft={Number(new URLSearchParams(location.search).get('draft')) || null}
            onSaved={(href, saved) => {
              setNotice({ path: href, notice: saved })
              navigate(href)
            }}
            onCancel={navigate}
            onNavigate={navigate}
            onRedirect={(href) => navigate(href, { replace: true })}
          />
        )}
        {page.page === 'not-found' && (
          <section className="page">
            <h1>Page not found</h1>
            <p>
              <a href="/" onClick={(event) => follow(event, '/')}>
                Go to the dashboard
              </a>
            </p>
          </section>
        )}
      </main>
    </div>
  )
}
