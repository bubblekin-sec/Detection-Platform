import { useState } from 'react'

/**
 * A field's text while it is being typed, applied on blur or Enter so typing doesn't make an undo step per key. It
 * starts again from `value` whenever `value` changes (an undo, a rename, another step's field): React's way of adjusting
 * state when a prop changes, without an effect.
 */
export function useDraft<T>(value: T): [T, (next: T) => void] {
  const [draft, setDraft] = useState(value)
  const [seen, setSeen] = useState(value)
  if (!Object.is(seen, value)) {
    setSeen(value)
    setDraft(value)
  }
  return [draft, setDraft]
}
