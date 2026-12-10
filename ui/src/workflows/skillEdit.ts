import type { Place } from './canvasEdit'
import type { SkillDoc } from './definitions'

export interface SkillProblem {
  path: string | null
  message: string
}

/** A skill being written or changed beside the canvas. */
export interface SkillEdit {
  document: SkillDoc
  saved: { document: SkillDoc; version: number } | null // what it started from; null for a new skill
  usedBy: string[] // the workflows that already call it
  // Where it goes once saved: a new step at a place, the step that runs it, or nowhere (a proposal's skill).
  target: { place: Place } | { step: string } | null
  wires: Record<string, string> // input field -> the reference it was taken from
  fromAssistant: boolean
}

export function isSkillDirty(edit: SkillEdit | null): boolean {
  return edit !== null && (edit.fromAssistant || JSON.stringify(edit.document) !== JSON.stringify(edit.saved?.document ?? BLANK_SKILL))
}

export const BLANK_SKILL: SkillDoc = {
  name: '', slug: '', description: '', instructions: '', model_tier: 'fast', limits: { max_output_tokens: 2000 },
  input_schema: { type: 'object', properties: {}, required: [] },
  output_schema: { type: 'object', properties: {}, required: [] },
}

/** A slug made from a name: "Extract IOCs" -> "extract-iocs". */
export function slugFrom(name: string): string {
  return name.toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 63).replace(/-+$/, '')
}
