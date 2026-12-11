import { useEffect, useState } from 'react'

import { getDefinition, type WorkflowRun } from '../api'
import { storedSteps, type StepDoc } from './definitions'

/**
 * The steps of the version a run used, read once per run: a stale run's detail never describes the edited step. Null
 * while it loads, and when it couldn't be read (then nothing is said about which steps the version had).
 */
export function useRunVersion(slug: string | null, run: WorkflowRun | null | undefined): StepDoc[] | null {
  const key = slug && run ? `${run.workflow_version}@${slug}` : null
  const [found, setFound] = useState<{ key: string; steps: StepDoc[] | null } | null>(null)
  useEffect(() => {
    if (!key) return
    const at = key.indexOf('@')
    let current = true
    getDefinition('workflow', key.slice(at + 1), Number(key.slice(0, at)))
      .then((definition) => current && setFound({ key, steps: storedSteps(definition.document) }))
      .catch(() => current && setFound({ key, steps: null }))
    return () => {
      current = false
    }
  }, [key])
  return found && found.key === key ? found.steps : null
}
