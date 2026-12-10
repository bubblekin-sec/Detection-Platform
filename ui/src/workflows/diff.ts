/** A line-by-line comparison of two library documents (workflow, skill, data query, hunting query). */

type Doc = Record<string, unknown>

export interface DiffLine {
  kind: 'same' | 'added' | 'removed' | 'skipped' // skipped: `text` says how many unchanged lines were left out
  text: string
}

/** The lines of one part of the document that changed: a long text field by its name, or the rest as JSON (`name` null). */
export interface DiffSection {
  name: string | null
  lines: DiffLine[]
}

export interface DocumentDiff {
  sections: DiffSection[] // only those that changed
  added: number
  removed: number
}

const CONTEXT = 3 // unchanged lines kept either side of a change
const LONG_TEXT = 120
const MAX_CELLS = 4_000_000 // past this, a changed block is shown as removed then added rather than matched line by line

function isObject(value: unknown): value is Doc {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** A field the document itself has: `constructor` or `toString` is a field only when someone wrote one. */
function own(document: Doc, key: string): unknown {
  return Object.hasOwn(document, key) ? document[key] : undefined
}

/** `value` with its objects' keys in the order `like` has them, so writing the same fields in another order isn't a change. */
function inOrderOf(value: unknown, like: unknown): unknown {
  if (Array.isArray(value)) {
    const before = Array.isArray(like) ? like : []
    const named = (item: unknown) => (isObject(item) ? (item.id ?? item.name) : undefined)
    return value.map((item, index) => {
      const name = named(item) // steps and inputs keep their counterpart when one is added before them
      return inOrderOf(item, name === undefined ? before[index] : before.find((candidate) => named(candidate) === name))
    })
  }
  if (!isObject(value)) return value
  const before = isObject(like) ? like : {}
  const keys = [
    ...Object.keys(before).filter((key) => Object.hasOwn(value, key)),
    ...Object.keys(value).filter((key) => !Object.hasOwn(before, key)),
  ]
  return Object.fromEntries(keys.map((key) => [key, inOrderOf(value[key], own(before, key))]))
}

export function diffLines(before: string[], after: string[]): DiffLine[] {
  let start = 0
  while (start < before.length && start < after.length && before[start] === after[start]) start++
  let end = 0
  while (end < before.length - start && end < after.length - start && before[before.length - 1 - end] === after[after.length - 1 - end]) end++
  const a = before.slice(start, before.length - end)
  const b = after.slice(start, after.length - end)
  const line = (kind: DiffLine['kind']) => (text: string): DiffLine => ({ kind, text })
  return [
    ...before.slice(0, start).map(line('same')),
    ...(a.length * b.length > MAX_CELLS ? [...a.map(line('removed')), ...b.map(line('added'))] : matched(a, b)),
    ...before.slice(before.length - end).map(line('same')),
  ]
}

/** The longest common subsequence of lines, removed lines before added ones. */
function matched(a: string[], b: string[]): DiffLine[] {
  const width = b.length + 1
  const common = new Uint32Array((a.length + 1) * width) // common[i, j]: matching lines in a[i..] and b[j..]
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      common[i * width + j] =
        a[i] === b[j] ? common[(i + 1) * width + j + 1] + 1 : Math.max(common[(i + 1) * width + j], common[i * width + j + 1])
    }
  }
  const lines: DiffLine[] = []
  let i = 0
  let j = 0
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) {
      lines.push({ kind: 'same', text: a[i] })
      i++
      j++
    } else if (j >= b.length || (i < a.length && common[(i + 1) * width + j] >= common[i * width + j + 1])) {
      lines.push({ kind: 'removed', text: a[i++] })
    } else {
      lines.push({ kind: 'added', text: b[j++] })
    }
  }
  return lines
}

const indent = (text: string) => text.length - text.trimStart().length

/**
 * Where line `index` of a JSON comparison is, outermost first: "steps › save › input". An object in a list is named by
 * its `id` or `name`, when it has one above the line.
 */
function placeOf(lines: DiffLine[], index: number): string {
  const other = lines[index].kind === 'added' ? 'removed' : 'added' // lines of the other version say nothing about this one
  const place: string[] = []
  let depth = indent(lines[index].text)
  let name: string | null = null // of the object whose fields are at `depth`
  for (let above = index - 1; above >= 0; above--) {
    const { kind, text } = lines[above]
    if (kind === other) continue
    if (indent(text) === depth) name = /^\s*"(?:id|name)": "(.*)",?$/.exec(text)?.[1] ?? name
    if (indent(text) >= depth) continue
    const key = /^\s*"(.*)": [{[]$/.exec(text)?.[1]
    if (key !== undefined) place.unshift(key)
    else if (name !== null) place.unshift(name)
    depth = indent(text)
    name = null
  }
  return place.join(' › ')
}

/** Long runs of unchanged lines replaced by one `skipped` line, which says where the next change is (`json`). */
function folded(lines: DiffLine[], json: boolean): DiffLine[] {
  const near = new Uint8Array(lines.length)
  lines.forEach((line, index) => {
    if (line.kind !== 'same') near.fill(1, Math.max(0, index - CONTEXT), index + CONTEXT + 1)
  })
  const kept: DiffLine[] = []
  for (let index = 0; index < lines.length; ) {
    let end = index
    while (end < lines.length && !near[end]) end++
    if (end - index > 1) {
      const next = json ? lines.findIndex((line, at) => at >= end && line.kind !== 'same') : -1
      const place = next < 0 ? '' : placeOf(lines, next)
      kept.push({ kind: 'skipped', text: `${end - index} unchanged lines${place && `, then in ${place}`}` })
    }
    else if (end > index) kept.push(lines[index])
    else kept.push(lines[end++])
    index = end
  }
  return kept
}

/** Top-level fields compared as text, not as one JSON string: instructions, a query, a long description. */
function longTexts(before: Doc, after: Doc): string[] {
  const long = (value: unknown) => typeof value === 'string' && (value.includes('\n') || value.length > LONG_TEXT)
  const text = (value: unknown) => value === undefined || typeof value === 'string'
  return [...new Set([...Object.keys(before), ...Object.keys(after)])].filter(
    (key) => (long(own(before, key)) || long(own(after, key))) && text(own(before, key)) && text(own(after, key)),
  )
}

export function diffDocuments(before: Doc, after: Doc): DocumentDiff {
  const texts = longTexts(before, after)
  const rest = (document: Doc) => Object.fromEntries(Object.entries(document).filter(([key]) => !texts.includes(key)))
  // Only at \n, so a change of line endings shows as one (the page marks the \r).
  const asLines = (value: unknown) => (typeof value === 'string' ? value.split('\n') : [])
  const compared: DiffSection[] = [
    ...texts.map((name) => ({ name, lines: diffLines(asLines(own(before, name)), asLines(own(after, name))) })),
    {
      name: null,
      lines: diffLines(
        JSON.stringify(rest(before), null, 2).split('\n'),
        JSON.stringify(inOrderOf(rest(after), rest(before)), null, 2).split('\n'),
      ),
    },
  ]
  const count = (kind: DiffLine['kind']) =>
    compared.reduce((sum, section) => sum + section.lines.filter((line) => line.kind === kind).length, 0)
  return {
    sections: compared
      .filter((section) => section.lines.some((line) => line.kind !== 'same'))
      .map((section) => ({ ...section, lines: folded(section.lines, section.name === null) })),
    added: count('added'),
    removed: count('removed'),
  }
}
