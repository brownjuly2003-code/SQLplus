import type { Scalar } from '@/api/report-types'
import type { RunResult } from './report-data'
import { encodeState } from './report-state'

// A drill answers with the first page of its target. The page is handed to
// the grid that the navigation of this drill opens and to nothing else: Back,
// a reload, a shared link and every later navigation run the report again.
let kept:
  | { slug: string; params: string; block: RunResult; leaving: boolean }
  | undefined

export function keepDrillBlock(
  slug: string,
  params: Record<string, Scalar>,
  block: RunResult,
) {
  kept = { slug, params: encodeState(params), block, leaving: false }
}

/** The router reports every navigation: the first one is the drill itself. */
export function drillNavigation() {
  if (kept?.leaving) kept = undefined
  else if (kept) kept.leaving = true
}

export function takeDrillBlock(
  slug: string,
  params: Record<string, Scalar>,
): RunResult | undefined {
  const block =
    kept?.slug === slug && kept.params === encodeState(params)
      ? kept.block
      : undefined
  kept = undefined
  return block
}

/** The session the page was read in is over: nobody takes it any more. */
export function dropDrillBlock() {
  kept = undefined
}
