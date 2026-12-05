import type { AgentTrace } from '../api'
import { plural } from '../format'
import { callText, STOP_TEXT } from './coverage'

/** An agent step's tool calls, in order, with what came of each: how many turns it took and why it stopped. */
export function AgentCalls({ trace, label }: { trace: AgentTrace; label: string }) {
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
              </li>
            )
          })}
        </ol>
      )}
    </>
  )
}
