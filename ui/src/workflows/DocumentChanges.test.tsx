import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'

import { DocumentChanges } from './DocumentChanges'

it('writes out characters that would not show, so an approver reads what the model will', () => {
  const hidden = `Summarise.${String.fromCodePoint(0xe0041)} \u202Etxt\u200B\tend`
  render(<DocumentChanges before={{ instructions: 'One.\nTwo.' }} after={{ instructions: `One.\n${hidden}` }} />)

  const added = screen.getByRole('group', { name: 'instructions' }).querySelector('ins')!
  expect(added.textContent).toBe('Summarise.U+E0041 U+202EtxtU+200B\tend')
  expect(added.querySelectorAll('mark')).toHaveLength(3)
})
