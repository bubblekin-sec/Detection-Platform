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

/** "2 Dec 2026, 14:02 UTC": when a definition version was saved. */
export function formatDate(value: string): string {
  return `${DATE_TIME.format(new Date(value))} UTC`
}
