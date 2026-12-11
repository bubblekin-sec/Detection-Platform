import type { MouseEvent } from 'react'

import type { DefinitionKind } from './api'

export type Route =
  | { page: 'dashboard' }
  | { page: 'sources' }
  | { page: 'articles' }
  | { page: 'article'; id: number }
  | { page: 'review' }
  | { page: 'workflow-runs' } // ?workflow=&status=&article=
  | { page: 'workflow-run'; id: number }
  | { page: 'library' }
  | { page: 'definition'; kind: DefinitionKind; slug: string; version: number | null } // null: the latest
  | { page: 'definition-edit'; kind: DefinitionKind; slug: string } // ?from=<version> or ?draft=<id>
  | { page: 'definition-new'; kind: DefinitionKind } // ?draft=<id>
  | { page: 'assistant' }
  | { page: 'tool-request'; id: number } // a draft of kind tool_request
  | { page: 'tool'; name: string } // a tool built into the platform
  | { page: 'data-query'; name: string; version: number | null } // ?view=overview|json|history
  | { page: 'data-query-edit'; name: string } // ?from=<version> or ?draft=<id>
  | { page: 'data-query-new' } // ?draft=<id>
  | { page: 'hunting-query'; name: string; version: number | null } // ?view=overview|json|history
  | { page: 'hunting-query-edit'; name: string } // ?from=<version> or ?draft=<id>
  | { page: 'hunting-query-new' } // ?draft=<id>
  | { page: 'not-found' }

const KINDS: Record<string, DefinitionKind> = { workflows: 'workflow', skills: 'skill' }

/** A library page: the latest version (or `version`), with its view (`?view=`). */
export function definitionHref(kind: DefinitionKind, slug: string, options: { version?: number | null; view?: string } = {}) {
  const base = `/library/${kind}s/${slug}${options.version ? `/versions/${options.version}` : ''}`
  return options.view ? `${base}?view=${options.view}` : base
}

/** A saved data query's page: the latest version (or `version`), with its view (`?view=`). */
export function dataQueryHref(name: string, options: { version?: number | null; view?: string } = {}) {
  const base = `/library/data-queries/${name}${options.version ? `/versions/${options.version}` : ''}`
  return options.view ? `${base}?view=${options.view}` : base
}

/** A saved hunting query's page: the latest version (or `version`), with its view (`?view=`). */
export function huntingQueryHref(name: string, options: { version?: number | null; view?: string } = {}) {
  const base = `/library/hunting-queries/${name}${options.version ? `/versions/${options.version}` : ''}`
  return options.view ? `${base}?view=${options.view}` : base
}

/** Path without a trailing slash (except the root). */
export function normalize(path: string): string {
  return path.length > 1 ? path.replace(/\/+$/, '') : path
}

export function route(path: string): Route {
  if (path === '/') return { page: 'dashboard' }
  if (path === '/sources') return { page: 'sources' }
  if (path === '/articles') return { page: 'articles' }
  if (path === '/review') return { page: 'review' }
  const article = /^\/articles\/(\d+)$/.exec(path)
  if (article) return { page: 'article', id: Number(article[1]) }
  if (path === '/workflow-runs') return { page: 'workflow-runs' }
  const run = /^\/workflow-runs\/(\d+)$/.exec(path)
  if (run) return { page: 'workflow-run', id: Number(run[1]) }
  if (path === '/library') return { page: 'library' }
  if (path === '/library/assistant') return { page: 'assistant' }
  const toolRequest = /^\/library\/tool-requests\/(\d+)$/.exec(path)
  if (toolRequest) return { page: 'tool-request', id: Number(toolRequest[1]) }
  const tool = /^\/library\/tools\/([a-z][a-z0-9_]{0,63})$/.exec(path)
  if (tool) return { page: 'tool', name: tool[1] }
  if (path === '/library/new/data-query') return { page: 'data-query-new' }
  const query = /^\/library\/data-queries\/([a-z][a-z0-9_]{2,62})(?:\/versions\/(\d+)|\/(edit))?$/.exec(path)
  if (query) {
    const [, name, version, edit] = query
    if (edit) return { page: 'data-query-edit', name }
    return { page: 'data-query', name, version: version ? Number(version) : null }
  }
  if (path === '/library/new/hunting-query') return { page: 'hunting-query-new' }
  const hunting = /^\/library\/hunting-queries\/([a-z][a-z0-9_]{2,62})(?:\/versions\/(\d+)|\/(edit))?$/.exec(path)
  if (hunting) {
    const [, huntingName, huntingVersion, huntingEdit] = hunting
    if (huntingEdit) return { page: 'hunting-query-edit', name: huntingName }
    return { page: 'hunting-query', name: huntingName, version: huntingVersion ? Number(huntingVersion) : null }
  }
  // "new" has its own segment: a definition may be called "new"
  const created = /^\/library\/new\/(workflow|skill)$/.exec(path)
  if (created) return { page: 'definition-new', kind: created[1] as DefinitionKind }
  const definition = /^\/library\/(workflows|skills)\/([a-z0-9][a-z0-9-]{0,62})(?:\/versions\/(\d+)|\/(edit))?$/.exec(path)
  if (definition) {
    const [, kinds, slug, version, edit] = definition
    if (edit) return { page: 'definition-edit', kind: KINDS[kinds], slug }
    return { page: 'definition', kind: KINDS[kinds], slug, version: version ? Number(version) : null }
  }
  return { page: 'not-found' }
}

/**
 * A page with unsaved work (the definition editor) registers a guard; in-app navigation asks it first. Closing or
 * reloading the tab is covered by the page's own `beforeunload` handler.
 */
let leaveGuard: (() => boolean) | null = null

export function setLeaveGuard(guard: (() => boolean) | null) {
  leaveGuard = guard
}

export function mayLeave(): boolean {
  return leaveGuard ? leaveGuard() : true
}

/**
 * Handle a click on an internal link in place (history navigation). Modified or non-left clicks are left to the
 * browser, so Ctrl/Cmd/Shift-click still opens the link's real href in a new tab or window.
 */
export function followLink(event: MouseEvent<HTMLAnchorElement>, go: () => void): void {
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
    return
  }
  event.preventDefault()
  go()
}

/** Scroll an element into view (instantly when the reader prefers reduced motion) and move focus to it. */
export function reveal(element: HTMLElement) {
  const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  element.scrollIntoView?.({ block: 'center', behavior: reduced ? 'auto' : 'smooth' })
  element.focus({ preventScroll: true })
}
