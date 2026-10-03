import { expect, type Locator, type Page } from '@playwright/test'

/**
 * Scrolls the report grid to the bottom until `reached` is in the DOM.
 * One scroll is not enough right after a block has loaded: AG Grid keeps its
 * vertical scrollbar hidden for a moment and then grows it in two steps, so a
 * single `scrollTop = scrollHeight` can do nothing or stop short of the last
 * row, and the next block is never requested.
 */
export async function scrollBottomUntil(page: Page, reached: Locator) {
  const viewport = page.locator('.ag-body-vertical-scroll-viewport')
  await expect(async () => {
    await viewport.evaluate((element) => {
      element.scrollTop = element.scrollHeight
    })
    await expect(reached).toBeAttached({ timeout: 500 })
  }).toPass({ timeout: 15_000 })
}
