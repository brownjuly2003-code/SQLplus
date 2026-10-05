// One-shot hand-over from the history screen to the editor it opens after a
// rollback: the editor announces it once and the notice is gone.
let notice: { slug: string; revisionNo: number; at: number } | null = null

export function announceRollback(slug: string, revisionNo: number) {
  notice = { slug, revisionNo, at: Date.now() }
}

export function rollbackNotice(slug: string) {
  return notice && notice.slug === slug && Date.now() - notice.at < 30_000
    ? notice.revisionNo
    : null
}

export function clearRollbackNotice() {
  notice = null
}
