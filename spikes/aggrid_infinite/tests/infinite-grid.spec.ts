import { expect, test, type Page, type Request } from '@playwright/test';

type SortEntry = { colId: string; sort: 'asc' | 'desc' };
type LoggedRequest = {
  generation: number;
  limit: number;
  offset: number;
  sort: SortEntry[];
};

async function requestLog(page: Page): Promise<LoggedRequest[]> {
  const text = await page.getByTestId('request-log').textContent();
  return JSON.parse(text ?? '[]') as LoggedRequest[];
}

async function waitForRequest(
  page: Page,
  predicate: (entry: LoggedRequest) => boolean,
): Promise<void> {
  await expect.poll(async () => (await requestLog(page)).some(predicate)).toBe(true);
}

async function openLoadedGrid(page: Page, query = '?dataset=1000'): Promise<void> {
  await page.goto(`/${query}`);
  await waitForRequest(page, (entry) => entry.offset === 0);
  await expect(page.locator('.ag-row[row-index="0"] [col-id="name"]')).toBeVisible();
}

async function ensureIndexVisible(page: Page, rowIndex: number): Promise<void> {
  await page.evaluate((index) => {
    window.__agGridSpike?.ensureIndexVisible(index, 'top');
  }, rowIndex);
}

test('keeps lastRow unknown until exact EOF', async ({ page }) => {
  await openLoadedGrid(page);

  await expect(page.getByTestId('last-row')).toHaveText('-1');
  await ensureIndexVisible(page, 999);
  await waitForRequest(page, (entry) => entry.offset === 900);

  await expect(page.getByTestId('last-row')).toHaveText('1000');
  await expect(page.locator('.ag-row[row-index="999"] [col-id="name"]')).toHaveText(
    'Row 0999',
  );
});

test('sort purges old blocks and restarts at offset zero', async ({ page }) => {
  await openLoadedGrid(page);
  await ensureIndexVisible(page, 250);
  await waitForRequest(page, (entry) => entry.offset === 200);

  await page.locator('.ag-header-cell[col-id="value"]').click();
  await waitForRequest(
    page,
    (entry) => entry.offset === 0 && entry.sort[0]?.colId === 'value' && entry.sort[0]?.sort === 'asc',
  );

  await expect(page).toHaveURL(/sort=value%3Aasc/);
  await expect(page).toHaveURL(/offset=0/);
  await expect(page.getByTestId('last-row')).toHaveText('-1');
  await expect(page.locator('.ag-row[row-index="1"] [col-id="value"]')).toHaveText('1');
});

test('aborts a superseded request and ignores its late completion', async ({ page }) => {
  let resolveHeldRequest: ((request: Request) => void) | undefined;
  const heldRequest = new Promise<Request>((resolve) => {
    resolveHeldRequest = resolve;
  });
  let held = false;

  await page.route('**/api/rows?*', async (route) => {
    const body = route.request().postDataJSON() as { sort: SortEntry[] };
    if (!held && body.sort.length === 0) {
      held = true;
      resolveHeldRequest?.(route.request());
      await new Promise((resolve) => setTimeout(resolve, 700));
    }
    try {
      await route.continue();
    } catch {
      // The old intercepted request is expected to have been aborted by the page.
    }
  });

  const failedRequest = page.waitForEvent(
    'requestfailed',
    (request) => request.url().includes('/api/rows') && request.postDataJSON().sort.length === 0,
  );
  await page.goto('/?dataset=1000');
  await heldRequest;
  await page.locator('.ag-header-cell[col-id="value"]').click();

  await waitForRequest(
    page,
    (entry) => entry.offset === 0 && entry.sort[0]?.colId === 'value' && entry.sort[0]?.sort === 'asc',
  );
  const request = await failedRequest;
  expect(request.failure()?.errorText).toMatch(/abort|cancel/i);
  await expect(page.getByTestId('aborted-requests')).toHaveText('1');
  await expect(page.getByTestId('ignored-completions')).toHaveText('1');
  await expect(page.locator('.ag-row[row-index="1"] [col-id="value"]')).toHaveText('1');
});

test('row cap is terminal and shows the truncation banner', async ({ page }) => {
  await openLoadedGrid(page, '?dataset=1000&cap=150');
  await ensureIndexVisible(page, 149);
  await waitForRequest(page, (entry) => entry.offset === 100);

  await expect(page.getByTestId('last-row')).toHaveText('150');
  await expect(page.getByRole('alert')).toContainText('обрезано');
  await expect
    .poll(async () => (await requestLog(page)).every((entry) => entry.offset < 150))
    .toBe(true);
});

test('arrow keys move focus between grid cells', async ({ page }) => {
  await openLoadedGrid(page, '?dataset=100');
  const firstCell = page.locator('.ag-row[row-index="0"] [col-id="id"]');
  await firstCell.click();
  await expect(page.getByTestId('focused-cell')).toHaveText('0:id');

  await page.keyboard.press('ArrowRight');
  await expect(page.getByTestId('focused-cell')).toHaveText('0:name');
  await page.keyboard.press('ArrowDown');
  await expect(page.getByTestId('focused-cell')).toHaveText('1:name');
});

test('sort and scroll offset survive a reload through the URL', async ({ page }) => {
  await openLoadedGrid(page);
  const valueHeader = page.locator('.ag-header-cell[col-id="value"]');
  await valueHeader.click();
  await expect(page).toHaveURL(/sort=value%3Aasc/);
  await valueHeader.click();
  await expect(page).toHaveURL(/sort=value%3Adesc/);

  await ensureIndexVisible(page, 320);
  await expect(page).toHaveURL(/offset=320/);
  const savedUrl = page.url();

  await page.reload();
  await waitForRequest(
    page,
    (entry) => entry.offset === 300 && entry.sort[0]?.colId === 'value' && entry.sort[0]?.sort === 'desc',
  );
  await expect(page.locator('.ag-header-cell[col-id="value"]')).toHaveAttribute(
    'aria-sort',
    'descending',
  );
  await expect(page.getByTestId('first-visible-row')).toHaveText('320');
  expect(page.url()).toBe(savedUrl);
});

declare global {
  interface Window {
    __agGridSpike?: {
      ensureIndexVisible(rowIndex: number, position?: 'top' | 'middle' | 'bottom'): void;
    };
  }
}
