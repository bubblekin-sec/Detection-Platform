import { Component, type ReactNode } from 'react'

/**
 * Keeps a graph failure inside the graph: a half-edited document whose fields have the wrong types, or a graph chunk
 * that fails to load after a redeploy, shows `fallback` instead of unmounting the page (and an unsaved edit with it).
 * A new `resetKey` (the next document) tries again.
 */
export class GraphBoundary extends Component<
  { children: ReactNode; fallback: string; resetKey: unknown },
  { failed: boolean; resetKey: unknown }
> {
  state = { failed: false, resetKey: this.props.resetKey }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  static getDerivedStateFromProps(props: { resetKey: unknown }, state: { resetKey: unknown }) {
    return props.resetKey !== state.resetKey ? { failed: false, resetKey: props.resetKey } : null
  }

  render() {
    return this.state.failed ? <p className="muted">{this.props.fallback}</p> : this.props.children
  }
}
