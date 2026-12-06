/**
 * Where things are in JSON text: one strict scan gives each value's position by path ("steps.4.input.text", array
 * indexes as numbers) or the first syntax error. The definition editor uses it to put the API's "field.path: message"
 * errors on the line that caused them.
 */

export interface Span {
  start: number // the key (or, for an array element or the root, the value) starts here
  end: number // and the value ends here
}

export interface JsonScan {
  spans: Map<string, Span>
  error: { offset: number; message: string } | null
}

class SyntaxProblem extends Error {
  readonly offset: number

  constructor(offset: number, message: string) {
    super(message)
    this.offset = offset
  }
}

const NUMBER = /-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/y

export function scanJson(text: string): JsonScan {
  const spans = new Map<string, Span>()
  let at = 0

  const join = (parent: string, segment: string) => (parent ? `${parent}.${segment}` : segment)
  const space = () => {
    while (at < text.length && ' \t\n\r'.includes(text[at])) at += 1
  }
  const expected = (what: string): never => {
    throw new SyntaxProblem(at, at >= text.length ? `unexpected end of text, expected ${what}` : `expected ${what}`)
  }

  function string(): string {
    const start = at
    at += 1 // the opening quote
    while (at < text.length && text[at] !== '"') {
      if (text.charCodeAt(at) < 0x20) throw new SyntaxProblem(at, 'line break or control character inside a string')
      if (text[at] === '\\') {
        const escape = text[at + 1]
        if (escape === 'u' ? !/^[0-9a-fA-F]{4}$/.test(text.slice(at + 2, at + 6)) : !'"\\/bfnrt'.includes(escape ?? '')) {
          throw new SyntaxProblem(at, 'invalid escape in a string')
        }
        at += escape === 'u' ? 6 : 2
      } else {
        at += 1
      }
    }
    if (at >= text.length) throw new SyntaxProblem(start, 'string is never closed')
    at += 1
    return JSON.parse(text.slice(start, at)) as string
  }

  function value(path: string, start: number) {
    space()
    const from = at
    const char = text[at]
    if (char === '{') {
      at += 1
      space()
      if (text[at] === '}') at += 1
      else {
        for (;;) {
          space()
          if (text[at] !== '"') expected('a key in double quotes')
          const keyStart = at
          const key = string()
          space()
          if (text[at] !== ':') expected(':')
          at += 1
          value(join(path, key), keyStart)
          space()
          if (text[at] === ',') at += 1
          else if (text[at] === '}') {
            at += 1
            break
          } else expected(', or }')
        }
      }
    } else if (char === '[') {
      at += 1
      space()
      if (text[at] === ']') at += 1
      else {
        for (let index = 0; ; index += 1) {
          space()
          value(join(path, String(index)), at)
          space()
          if (text[at] === ',') at += 1
          else if (text[at] === ']') {
            at += 1
            break
          } else expected(', or ]')
        }
      }
    } else if (char === '"') {
      string()
    } else if (text.startsWith('true', at) || text.startsWith('null', at)) {
      at += 4
    } else if (text.startsWith('false', at)) {
      at += 5
    } else {
      NUMBER.lastIndex = at
      const number = NUMBER.exec(text)
      if (!number) expected('a value')
      at += number![0].length
    }
    spans.set(path, { start: Math.min(start, from), end: at })
  }

  try {
    value('', 0)
    space()
    if (at < text.length) throw new SyntaxProblem(at, 'unexpected text after the end of the document')
    return { spans, error: null }
  } catch (problem) {
    if (problem instanceof SyntaxProblem) return { spans, error: { offset: problem.offset, message: problem.message } }
    throw problem
  }
}

/** The span of `path`, or of its longest prefix that exists (`exact` false): a missing key points at its parent. */
export function locate(scan: JsonScan, path: string): { span: Span; exact: boolean } | null {
  const segments = path ? path.split('.') : []
  for (let length = segments.length; length >= 0; length -= 1) {
    const span = scan.spans.get(segments.slice(0, length).join('.'))
    if (span) return { span, exact: length === segments.length }
  }
  return null
}

/** 1-based line and column of an offset. */
export function lineColumn(text: string, offset: number): { line: number; column: number } {
  const before = text.slice(0, offset)
  const line = before.split('\n').length
  return { line, column: offset - before.lastIndexOf('\n') }
}

/** The offsets of the line an offset is on, so the editor can select the whole key line. */
export function lineSpan(text: string, offset: number): { start: number; end: number } {
  const start = text.lastIndexOf('\n', offset - 1) + 1
  const next = text.indexOf('\n', offset)
  return { start, end: next === -1 ? text.length : next }
}

/** Selects the line holding `offset` in a text area and scrolls it into view. */
export function selectLine(element: HTMLTextAreaElement, offset: number) {
  const { start, end } = lineSpan(element.value, offset)
  element.focus()
  element.setSelectionRange(start, end)
  // Bring the line into view: browsers scroll to the caret only on some selection changes.
  const lineHeight = parseFloat(getComputedStyle(element).lineHeight) || 18
  element.scrollTop = Math.max(0, (lineColumn(element.value, offset).line - 3) * lineHeight)
}
