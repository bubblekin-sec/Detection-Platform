import { useState } from 'react'

import type { AgentCall, AgentTrace } from '../api'
import { plural } from '../format'
import { callText, STOP_TEXT } from './coverage'
import { OutputView } from './OutputView'

/** An agent step's tool calls, in order, with what came of each: how many turns it took and why it stopped. `detailed`
 * also offers each call's whole input and output. */
export function AgentCalls({ trace, label, detailed = false }: { trace: AgentTrace; label: string; detailed?: boolean }) {
  return (
    <>
      <p className="muted small">
        {plural(trace.turns, 'turn')}, {STOP_TEXT[trace.stop]}.
      </p>
      {trace.calls.length > 0 && (
        <ol className="agent-calls small" aria-label={label}>
          {trace.calls.map((call, position) => {
            const text = callText(call)
            return (
              <li key={position}>
                <code>{call.tool}</code> <span className="muted">{text.input}</span> <span>→ {text.result}</span>
                {detailed && <CallDetail call={call} position={position} />}
              </li>
            )
          })}
        </ol>
      )}
    </>
  )
}

/** One call in full, rendered only while open. Both sides can hold fetched text, so `OutputView` shows them as text. */
function CallDetail({ call, position }: { call: AgentCall; position: number }) {
  const [open, setOpen] = useState(false)
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        Input and output<span className="visually-hidden"> of call {position + 1}, {call.tool}</span>
      </summary>
      {open && (
        <>
          <p className="call-part">Given</p>
          {call.input && Object.keys(call.input).length > 0 ? <OutputView value={call.input} /> : <p className="muted">No inputs.</p>}
          <p className="call-part">Returned</p>
          {call.error ? <p className="warning">{call.error}</p> : <OutputView value={call.output} />}
        </>
      )}
    </details>
  )
}
