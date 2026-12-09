import { describe, expect, it } from 'vitest'

import { queuedBy, triggerText } from './definitions'

describe('Schedules in words', () => {
  it('names the days and times', () => {
    expect(triggerText({ type: 'schedule', daily_at: '07:00' })).toBe('Runs every day at 07:00 UTC.')
    expect(triggerText({ type: 'schedule', daily_at: '07:00', days: ['mon', 'tue', 'wed', 'thu', 'fri'] })).toBe(
      'Runs on weekdays at 07:00 UTC.')
    expect(triggerText({ type: 'schedule', daily_at: ['18:00', '00:00', '06:00', '12:00'], days: ['sat', 'sun'] })).toBe(
      'Runs at weekends at 00:00, 06:00, 12:00 and 18:00 UTC.')
    expect(triggerText({ type: 'schedule', daily_at: '09:15', days: ['wed'] })).toBe('Runs on Wed at 09:15 UTC.')
  })

  it('says which fire queued a run, with its time when the schedule has several', () => {
    expect(queuedBy({ type: 'schedule', key: 'schedule:2026-12-09' })?.text).toBe('Queued by the schedule (2026-12-09)')
    expect(queuedBy({ type: 'schedule', key: 'schedule:2026-12-09T09:00' })?.text).toBe(
      'Queued by the schedule (2026-12-09 09:00 UTC)')
    expect(queuedBy({ type: 'new_article', key: 'article:12' })).toEqual({ text: 'Queued by new article #12', articleId: 12 })
  })
})
