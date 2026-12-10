import { describe, expect, it } from 'vitest'

import { diffDocuments, diffLines, type DocumentDiff } from './diff'

const shown = (diff: DocumentDiff) =>
  diff.sections.flatMap((section) =>
    section.lines.filter((line) => line.kind === 'added' || line.kind === 'removed').map((line) => `${line.kind === 'added' ? '+' : '-'}${line.text.trim()}`),
  )

describe('diffDocuments', () => {
  it('finds nothing when only the order of the fields differs', () => {
    const before = { name: 'A', steps: [{ id: 'one', tool: 'x' }, { id: 'two', tool: 'y' }] }
    const after = { steps: [{ tool: 'x', id: 'one' }, { tool: 'y', id: 'two' }], name: 'A' }

    expect(diffDocuments(before, after)).toEqual({ sections: [], added: 0, removed: 0 })
  })

  it('shows only the step that was inserted, not the ones it moved down', () => {
    const before = { steps: [{ id: 'one', tool: 'x' }, { id: 'two', tool: 'y' }] }
    const after = { steps: [{ id: 'one', tool: 'x' }, { id: 'new', tool: 'z' }, { tool: 'y', id: 'two' }] }

    const diff = diffDocuments(before, after)

    expect([diff.added, diff.removed]).toEqual([4, 0])
    expect(shown(diff).join(' ')).toContain('"id": "new"')
  })

  it('compares long text line by line under its own name, and folds what did not change', () => {
    const lines = Array.from({ length: 20 }, (_, index) => `Rule ${index}.`)
    const before = { name: 'A', instructions: lines.join('\n') }
    const after = { name: 'A', instructions: lines.with(10, 'Never guess.').join('\n') }

    const diff = diffDocuments(before, after)

    expect(diff.sections.map((section) => section.name)).toEqual(['instructions'])
    expect(shown(diff)).toEqual(['-Rule 10.', '+Never guess.'])
    expect(diff.sections[0].lines.filter((line) => line.kind === 'skipped').map((line) => line.text)).toEqual([
      '7 unchanged lines', '6 unchanged lines',
    ])
  })

  it('shows a field whose name every object inherits', () => {
    const before = { steps: [{ id: 'one', tool: 'x' }], input_schema: { properties: { text: { type: 'string' } } } }
    const added = JSON.parse(`{"steps": [{"id": "one", "tool": "x"}, {"id": "two", "input": {"toString": "$input.x"}}],
      "input_schema": {"properties": {"text": {"type": "string"}, "constructor": {"type": "string"}, "__proto__": {"type": "string"}}}}`) as Record<string, unknown>

    const lines = shown(diffDocuments(before, added)).join('\n')

    expect(lines).toContain('"constructor"')
    expect(lines).toContain('"__proto__"')
    expect(lines).toContain('"toString": "$input.x"')
    expect(diffDocuments({ name: 'A' }, { name: 'A', constructor: 'x'.repeat(200) } as Record<string, unknown>).added).toBe(1)
  })

  it('says which step a change is in when the lines naming it are folded away', () => {
    const step = (id: string, last: number) => ({ id, type: 'tool', tool: 'x', input: { a: 1, b: 2, c: 3, d: 4, e: last } })
    const diff = diffDocuments(
      { steps: [step('one', 5), step('save', 5), step('end', 5)] },
      { steps: [step('one', 5), step('save', 6), step('end', 5)] },
    )

    expect(diff.sections[0].lines[0]).toEqual({ kind: 'skipped', text: expect.stringMatching(/unchanged lines, then in steps › save › input$/) })
  })

  it('counts a change of line endings', () => {
    expect(diffDocuments({ instructions: 'a\r\nb' }, { instructions: 'a\nb' })).toMatchObject({ added: 1, removed: 1 })
  })

  it('shows a long field that was added or removed', () => {
    const diff = diffDocuments({ name: 'A' }, { name: 'A', instructions: 'One.\nTwo.' })

    expect(shown(diff)).toEqual(['+One.', '+Two.'])
  })
})

describe('diffLines', () => {
  it('rebuilds both sides exactly, whatever changed', () => {
    const cases: [string[], string[]][] = [
      [[], ['a']], [['a'], []], [['a', 'b', 'a'], ['a', 'a']], [['x', 'a', 'b', 'c'], ['a', 'c', 'x', 'b']], [['a', 'a'], ['a']],
    ]
    for (const [before, after] of cases) {
      const lines = diffLines(before, after)
      expect(lines.filter((line) => line.kind !== 'added').map((line) => line.text)).toEqual(before)
      expect(lines.filter((line) => line.kind !== 'removed').map((line) => line.text)).toEqual(after)
    }
  })
})
