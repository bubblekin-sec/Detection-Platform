import { useEffect, useState } from 'react'

import {
  cancelWorkflowRun,
  describeError,
  getWorkflowRun,
  rerunWorkflowRun,
  startWorkflowRun,
  type WorkerStatus,
  type WorkflowRun,
} from '../api'
import { useWorkerStatus } from '../articleRun'
import { isRunActive } from './coverage'

export interface WorkflowRunState {
  run: WorkflowRun | null | undefined // undefined = loading, null = none (or it could not be loaded)
  active: boolean
  worker: WorkerStatus | null
  workerGone: boolean
  error: string | null
  busy: boolean // a cancel, re-run or new run request is in flight
  cancel: () => void
  rerun: () => Promise<WorkflowRun | null> // the new run, or null when it was refused (see `error`)
  start: (workflow: string, input: Record<string, unknown>, version?: number) => Promise<WorkflowRun | null> // the latest unless `version`
  reload: () => void // read the run again (a finished run isn't polled): after a decision, say
}

/**
 * One workflow run (`runId`, or none yet), polled while it is queued or running, with whether a worker is there to
 * pick it up. `start` and `rerun` queue a new run and return it; the caller decides whether to follow it.
 */
export function useWorkflowRun(runId: number | null | undefined, pollMs = 2000): WorkflowRunState {
  const [run, setRun] = useState<WorkflowRun | null | undefined>(runId === null ? null : undefined)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  // A different run id (or none) starts from scratch, so the previous run never shows under the new one.
  const [shownId, setShownId] = useState(runId)
  if (shownId !== runId) {
    setShownId(runId)
    setRun(runId === null ? null : undefined)
    setError(null)
  }

  const [reloads, setReloads] = useState(0)
  useEffect(() => {
    if (runId === null || runId === undefined) return
    let current = true
    getWorkflowRun(runId)
      .then((loaded) => current && setRun(loaded))
      .catch((failure) => {
        if (!current) return
        setRun(null)
        setError(`Could not load run #${runId}: ${describeError(failure)}`)
      })
    return () => {
      current = false
    }
  }, [runId, reloads])

  const active = isRunActive(run)
  const loadedId = run?.id
  useEffect(() => {
    if (!active || loadedId === undefined) return
    let cancelled = false
    const timer = setInterval(() => {
      getWorkflowRun(loadedId)
        .then((latest) => !cancelled && setRun(latest))
        .catch(() => {}) // keep polling through a transient error
    }, pollMs)
    return () => {
      cancelled = true
      clearInterval(timer)
    }
  }, [active, loadedId, pollMs])

  const worker = useWorkerStatus(active, pollMs)

  async function request<T>(what: string, call: () => Promise<T>): Promise<T | null> {
    setError(null)
    setBusy(true)
    try {
      return await call()
    } catch (failure) {
      setError(`Could not ${what}: ${describeError(failure)}`)
      return null
    } finally {
      setBusy(false)
    }
  }

  async function cancel() {
    if (!run) return
    // 409: it finished meanwhile; the next load shows how.
    const cancelled = await request('cancel the run', () => cancelWorkflowRun(run.id))
    if (cancelled) setRun(cancelled)
  }

  return {
    run,
    active,
    worker,
    workerGone: worker !== null && !worker.alive,
    error,
    busy,
    cancel: () => void cancel(),
    rerun: () => (run ? request('run the failed steps again', () => rerunWorkflowRun(run.id)) : Promise.resolve(null)),
    start: (workflow, input, version) => request('start the run', () => startWorkflowRun(workflow, input, version)),
    reload: () => setReloads((count) => count + 1),
  }
}
