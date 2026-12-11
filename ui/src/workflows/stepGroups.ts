import type { WorkflowStep } from '../api'

/** A top-level step's result with, for a for_each, its items' steps. */
export interface StepGroup {
  step: WorkflowStep
  inside: WorkflowStep[]
}

/** The run lists a for_each's item steps right after it, whichever step ids they have. */
export function groupSteps(steps: WorkflowStep[]): StepGroup[] {
  const groups: StepGroup[] = []
  for (const step of steps) {
    if (step.item_key === '') groups.push({ step, inside: [] })
    else groups.at(-1)?.inside.push(step)
  }
  return groups
}

/** A for_each's items in order, each with the steps that started for it. */
export function itemsOf(inside: WorkflowStep[]): [string, WorkflowStep[]][] {
  const items = new Map<string, WorkflowStep[]>()
  for (const step of inside) items.set(step.item_key, [...(items.get(step.item_key) ?? []), step])
  return [...items].sort(([a], [b]) => Number(a) - Number(b))
}
