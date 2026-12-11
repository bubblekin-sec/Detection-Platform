import type { ToolAccess, ToolInfo } from '../api'
import { dataQueryHref, huntingQueryHref } from '../routes'

/** What a tool touches, in words: a short label and the sentence that says what that means. */
export const ACCESS: Record<ToolAccess, { label: string; sentence: string }> = {
  computes: {
    label: 'Works on its input',
    sentence: 'Uses only what the step gives it and data built into the platform, such as ATT&CK. Reads nothing stored and sends nothing out.',
  },
  reads_platform: { label: 'Reads this platform', sentence: "Reads this platform's articles, runs, rules or catalog. Read-only." },
  reads_tenant: {
    label: 'Reads the tenant',
    sentence: 'Sends a query or read to the security platform tenant. Each call is recorded and counts against the daily cap.',
  },
  outside_service: {
    label: 'Sends to an outside service',
    sentence: 'Sends an indicator to a service outside the network, such as VirusTotal. Each lookup is recorded and capped.',
  },
  writes_draft: { label: 'Writes a draft', sentence: 'Writes a draft that a person reviews. Nothing it writes takes effect on its own.' },
  asks_person: { label: 'Asks a person', sentence: 'Files a decision for a person on the run page. The run finishes; the decision waits.' },
}

/** The words for an access kind, or null for one this screen doesn't know (a newer API) or none. */
export function accessWords(access: ToolAccess | null | undefined): { label: string; sentence: string } | null {
  return access && Object.hasOwn(ACCESS, access) ? ACCESS[access] : null
}

/** By reach: what stays inside first, what leaves the platform last. */
export const ACCESS_ORDER: ToolAccess[] = ['computes', 'reads_platform', 'writes_draft', 'asks_person', 'reads_tenant', 'outside_service']

/** Access words that a node card repeats under the tool's name: the ones that reach a person, the tenant or outside. */
export const NOTED_ACCESS = new Set<ToolAccess>(['reads_tenant', 'outside_service', 'writes_draft'])

export function callersLabel(forAgents: boolean): string {
  return forAgents ? 'Steps and agents' : 'Steps only'
}

export function callersText(forAgents: boolean): string {
  return forAgents
    ? "A workflow's fixed step may call it, and an agent skill may list it."
    : "Only a workflow's fixed step calls it. A skill that lists it is refused on save."
}

/** Where a tool is described: a saved query's own page, or the built-in tool's page. */
export function toolHref(tool: Pick<ToolInfo, 'name' | 'kind'>): string {
  if (tool.kind === 'data_query') return dataQueryHref(tool.name)
  if (tool.kind === 'hunting_query') return huntingQueryHref(tool.name)
  return `/library/tools/${encodeURIComponent(tool.name)}`
}

/** The farthest reach among some tools (an agent's), or null when none of them is known. */
export function widestAccess(names: string[], tools: ToolInfo[]): ToolAccess | null {
  let widest: ToolAccess | null = null
  for (const name of names) {
    const access = tools.find((tool) => tool.name === name)?.access
    if (access && ACCESS_ORDER.includes(access) && (widest === null || ACCESS_ORDER.indexOf(access) > ACCESS_ORDER.indexOf(widest))) widest = access
  }
  return widest
}

/** The first sentence of a description, for a list. */
export function firstSentence(text: string): string {
  const match = /^(.+?[.!?])(\s|$)/s.exec(text.trim())
  return match ? match[1] : text.trim()
}
