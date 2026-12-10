import { useEffect, useState } from 'react'

import { describeError, listTriggerFires, type TriggerFire } from '../api'
import { formatDate } from '../format'
import { followLink } from '../routes'
import { firedFor } from './definitions'

const LIMIT = 20

/** The times a workflow's trigger fired without starting a run, and why; nothing when there are none. */
export function HeldFires({ slug, onNavigate }: { slug: string; onNavigate: (href: string) => void }) {
  const [fires, setFires] = useState<TriggerFire[]>([])
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let current = true
    listTriggerFires(slug, { held: true, limit: LIMIT })
      .then((list) => current && setFires(list))
      .catch((failure) => current && setError(describeError(failure)))
    return () => {
      current = false
    }
  }, [slug])
  if (error) return <p className="muted small">Could not check for triggers that started no run: {error}</p>
  if (fires.length === 0) return null
  return (
    <section aria-labelledby="held-fires">
      <h3 id="held-fires">Triggered, but not run</h3>
      <p className="muted small">
        {fires.length >= LIMIT && `The latest ${LIMIT}. `}These are not tried again. Use Run to start one yourself.
      </p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">Trigger</th>
              <th scope="col">Fired</th>
              <th scope="col">Why it didn't run</th>
            </tr>
          </thead>
          <tbody>
            {fires.map((fire) => (
              <tr key={fire.key}>
                <th scope="row">
                  <FiredFor fire={fire} onNavigate={onNavigate} />
                </th>
                <td className="small">{formatDate(fire.fired_at)}</td>
                <td>{fire.detail ?? 'No reason was recorded.'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function FiredFor({ fire, onNavigate }: { fire: TriggerFire; onNavigate: (href: string) => void }) {
  const { text, articleId } = firedFor(fire)
  const label = text.charAt(0).toUpperCase() + text.slice(1)
  if (articleId === null || fire.article_title === null) return <>{label}</>
  const href = `/articles/${articleId}`
  return (
    <>
      <a href={href} onClick={(event) => followLink(event, () => onNavigate(href))}>
        {label}
      </a>{' '}
      <span className="muted">{fire.article_title}</span>
    </>
  )
}

/** What the latest firing of a live trigger did, beside the sentence that says when it runs. */
export function LastFire({
  slug,
  type,
  runsHref,
  onNavigate,
}: {
  slug: string
  type: string // the live trigger's
  runsHref: string
  onNavigate: (href: string) => void
}) {
  const [fire, setFire] = useState<TriggerFire | null | undefined>(undefined) // null: it has never fired
  useEffect(() => {
    let current = true
    listTriggerFires(slug, { limit: 1 })
      .then((list) => current && setFire(list[0] ?? null))
      .catch(() => {}) // an extra: the Runs view reports a failure
    return () => {
      current = false
    }
  }, [slug])
  if (fire === undefined) return null
  if (fire === null) return <p className="muted small">It hasn't fired yet.</p>
  // The latest fire was another kind of trigger's, saved in an earlier version.
  if (fire.type !== type) return <p className="muted small">It hasn't fired since the trigger was changed.</p>
  const href = fire.run_id === null ? runsHref : `/workflow-runs/${fire.run_id}`
  return (
    <p className="muted small">
      Last fired {formatDate(fire.fired_at)}
      {fire.run_id === null ? ', but started no run: ' : ': '}
      <a href={href} onClick={(event) => followLink(event, () => onNavigate(href))}>
        {fire.run_id === null ? 'see why' : `run #${fire.run_id}`}
      </a>
    </p>
  )
}
