export function money(value: number): string {
  return value < 0.01 && value > 0 ? `$${value.toFixed(4)}` : `$${value.toFixed(2)}`
}

const DATE_TIME = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  timeZone: 'UTC',
})

/** "2 Dec 2026, 14:02 UTC": when a definition version was saved. A value that isn't a time comes back unchanged. */
export function formatDate(value: string): string {
  const time = new Date(value)
  return Number.isNaN(time.getTime()) ? value : `${DATE_TIME.format(time)} UTC`
}

/** "23,410": counts and token totals. */
export function formatNumber(value: number): string {
  return value.toLocaleString('en-US')
}

/** "1 turn", "3 turns". */
export function plural(count: number, word: string, many = `${word}s`): string {
  return `${count} ${count === 1 ? word : many}`
}
