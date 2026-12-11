import { scheduleDays, scheduleTimes, type TriggerDoc, type WorkflowDoc } from './definitions'

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** The trigger when it starts runs without a person, else null (manual, missing, or not a trigger the engine knows). */
export function selfStarting(document: WorkflowDoc | null): TriggerDoc | null {
  const trigger: unknown = document?.trigger
  return isObject(trigger) && (trigger.type === 'schedule' || trigger.type === 'new_article') ? (trigger as TriggerDoc) : null
}

/** Whether saving `document` over `base` switches a trigger on or changes it: runs would start that no one started.
 * Keeping the live trigger arms nothing new, and switching one off is safe. */
export function armsTrigger(document: WorkflowDoc, base: WorkflowDoc | null): boolean {
  const next = selfStarting(document)
  const before = selfStarting(base)
  return next !== null && !(before !== null && sameTrigger(before, next))
}

/** The same trigger, however its fields are ordered or written ("07:00" or ["07:00"]; all seven days or none). */
export function sameTrigger(a: TriggerDoc, b: TriggerDoc): boolean {
  const canonical = (trigger: TriggerDoc) =>
    trigger.type === 'schedule'
      ? JSON.stringify([trigger.type, scheduleTimes(trigger), scheduleDays(trigger) ?? null, sortedKeys(trigger.input ?? {})])
      : JSON.stringify(sortedKeys(trigger))
  return canonical(a) === canonical(b)
}

function sortedKeys(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(sortedKeys)
  if (!isObject(value)) return value
  return Object.fromEntries(Object.keys(value).sort().map((key) => [key, sortedKeys(value[key])]))
}
