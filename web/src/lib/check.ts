// How the result of the picture check is told to the author: words and a sign, never colour alone.

import type { PictureCheck } from './types'

export interface CheckBadgeInfo {
  kind: 'passed' | 'failed' | 'unsure'
  text: string
}

/** The badge for a picture's check; null when there is nothing to say (not checked, or no check). */
export function checkBadge(check: PictureCheck | null | undefined): CheckBadgeInfo | null {
  switch (check?.status) {
    case 'passed':
      return { kind: 'passed', text: '✓ Checked' }
    case 'failed':
      return { kind: 'failed', text: `⚠ ${check.problems.join('; ') || 'Something looks wrong'}` }
    case 'unsure':
      return { kind: 'unsure', text: 'Checked (not sure)' }
    default:
      return null
  }
}
