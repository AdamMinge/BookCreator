import type { JobRun } from './types'

const LIVE = ['pending', 'running', 'paused']

/** The runs made for a target ("story", "plan", "character:max", ...): matched on the run's
 * `target`, never on its label. */
export function runsFor(runs: JobRun[], target: string): JobRun[] {
  return runs.filter((r) => r.target === target)
}

/** The runs whose target is `illustrations` (a batch) or `illustration:<id>`. */
export function pictureRuns(runs: JobRun[]): JobRun[] {
  return runs.filter((r) => r.target === 'illustrations' || r.target?.startsWith('illustration:'))
}

export const isLive = (runs: JobRun[]) => runs.some((r) => LIVE.includes(r.state))

/** The newest run's error when the newest run failed, else null (a later success clears it). */
export function lastFailure(runs: JobRun[]): string | null {
  const last = runs[runs.length - 1]
  return last && last.state === 'failed' ? (last.error ?? 'It did not work.') : null
}

/** Changes whenever one of the runs moves on: the step then fetches its view again. */
export const runKey = (runs: JobRun[]) => runs.map((r) => `${r.run_id}:${r.state}:${r.done}`).join('|')
