import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { OutputView } from './OutputView'

afterEach(() => vi.unstubAllGlobals())

describe('Output view', () => {
  it('shows odd shapes as written: deep nesting as JSON, mixed lists item by item, empty values', () => {
    render(
      <OutputView
        value={{
          empty: '',
          missing: null,
          nested: { a: { b: { c: { d: 'deep' } } } },
          mixed: ['one', 2, { three: 3 }],
          html: '<img src=x onerror=alert(1)>',
        }}
      />,
    )

    expect(screen.getByText('{"d":"deep"}')).toBeInTheDocument() // past three levels: JSON
    const mixed = screen.getByRole('list', { name: 'Mixed' })
    expect(within(mixed).getAllByRole('listitem')).toHaveLength(3)
    expect(screen.getByText('not given')).toBeInTheDocument()
    expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeInTheDocument() // text, never markup
    expect(document.querySelector('img')).toBeNull()
  })

  it('shows the first 50 rows of a long table until asked for all', async () => {
    const rows = Array.from({ length: 120 }, (_, index) => ({ value: `10.0.0.${index}`, type: 'ip' }))
    const user = userEvent.setup()
    render(<OutputView value={{ iocs: rows }} />)

    const table = screen.getByRole('table', { name: 'IOCs' })
    expect(within(table).getAllByRole('row')).toHaveLength(51) // the header and 50 rows
    await user.click(screen.getByRole('button', { name: 'Show all 120' }))
    expect(within(table).getAllByRole('row')).toHaveLength(121)
  })

  it('says so when the browser refuses to copy', async () => {
    const user = userEvent.setup()
    render(<OutputView value={{ iocs: ['203.0.113.50'] }} />)
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: () => Promise.reject(new Error('denied')) } })

    await user.click(screen.getByRole('button', { name: 'Copy IOCs' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Couldn't copy")
  })
})
