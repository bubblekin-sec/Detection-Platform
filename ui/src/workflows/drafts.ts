import type { Draft } from '../api'
import { dataQueryHref, huntingQueryHref } from '../routes'

/** Where a draft opens: its editor over the latest version (or as new), or a tool request's read-only page. */
export function draftHref(draft: Draft): string {
  if (draft.kind === 'tool_request') return `/library/tool-requests/${draft.id}`
  if (draft.kind === 'run_request') return `/library/workflows/${draft.slug}` // a proposal opens nowhere: its workflow
  if (draft.kind === 'data_query') {
    return draft.latest_version === null
      ? `/library/new/data-query?draft=${draft.id}`
      : `${dataQueryHref(draft.slug)}/edit?draft=${draft.id}`
  }
  if (draft.kind === 'hunting_query') {
    return draft.latest_version === null
      ? `/library/new/hunting-query?draft=${draft.id}`
      : `${huntingQueryHref(draft.slug)}/edit?draft=${draft.id}`
  }
  return draft.latest_version === null
    ? `/library/new/${draft.kind}?draft=${draft.id}`
    : `/library/${draft.kind}s/${draft.slug}/edit?draft=${draft.id}`
}

/** The skills a workflow document's steps (for_each sub-steps included) run. */
export function skillsUsed(document: Record<string, unknown>): Set<string> {
  const found = new Set<string>()
  const visit = (steps: unknown) => {
    if (!Array.isArray(steps)) return
    for (const step of steps) {
      if (typeof step !== 'object' || step === null) continue
      const { skill, steps: inner } = step as { skill?: unknown; steps?: unknown }
      if (typeof skill === 'string') found.add(skill)
      visit(inner)
    }
  }
  visit(document.steps)
  return found
}

/** The skill drafts this workflow draft was most likely checked against (`skill_drafts`, which nothing stores): for
 * each skill it runs, the run's last draft of that skill made before the workflow draft, if nobody has saved that
 * skill since. A new skill must be saved before the workflow can be; a changed one, or the workflow runs the old. */
export function unsavedSkillDrafts(workflow: Draft, runDrafts: Draft[]): Draft[] {
  const used = skillsUsed(workflow.document)
  const last = new Map<string, Draft>()
  for (const draft of runDrafts) {
    if (draft.kind !== 'skill' || !used.has(draft.slug) || draft.id > workflow.id) continue
    if ((last.get(draft.slug)?.id ?? -1) < draft.id) last.set(draft.slug, draft)
  }
  return [...last.values()]
    .filter((draft) => draft.latest_version === draft.base_version)
    .sort((a, b) => a.id - b.id)
}
