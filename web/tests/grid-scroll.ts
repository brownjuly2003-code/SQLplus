import { expect, type Locator, type Page } from '@playwright/test'

/**
 * Scrolls the report grid to the bottom until `reached` is in the DOM.
 * One scroll is not enough right after a block has loaded: AG Grid keeps its
 * vertical scrollbar hidden for a moment and then grows it in two steps, so a
 * single `scrollTop = scrollHeight` can do nothing or stop short of the last
 * row, and the next block is never requested.
 * `requested` settles once the page has asked for the block of `reached`;
 * from then on the grid only has to draw it. Scrolling again while a slow
 * block is on its way jumps past it: the grid asks for the next block, and
 * `reached` leaves the rendered rows.
 */
export async function scrollBottomUntil(
  page: Page,
  reached: Locator,
  requested?: Promise<unknown>,
) {
  const viewport = page.locator('.ag-body-vertical-scroll-viewport')
  let asked = false
  requested?.then(
    () => (asked = true),
    () => {},
  )
  await expect(async () => {
    if (!asked)
      await viewport.evaluate((element) => {
        element.scrollTop = element.scrollHeight
      })
    await expect(reached).toBeAttached({ timeout: 500 })
  }).toPass({ timeout: 15_000 })
}

/**
 * Sets the report grid scroll position until the expected effect is observed.
 * A single assignment can be lost while AG Grid's scrollbar is still hidden.
 */
export async function scrollTopUntil(
  page: Page,
  top: number,
  effect: () => Promise<void>,
) {
  const viewport = page.locator('.ag-body-vertical-scroll-viewport')
  await expect(async () => {
    await viewport.evaluate((element, value) => {
      element.scrollTop = value
    }, top)
    await effect()
  }).toPass({ timeout: 15_000 })
}
