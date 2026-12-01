import { expect, test } from '@playwright/test';
import { resetAndSeed } from './seed';

/**
 * The test harness has no `LLM_API_KEY`, so recommendations are switched off.
 * The section used to render nothing at all in that case, which read as a page
 * that had not finished loading.
 */
test.beforeEach(async ({ request }) => {
    await resetAndSeed(request);
});

test('the home page says why there are no recommendations', async ({ page }) => {
    await page.goto('/');

    await expect(page.getByRole('heading', { name: 'Recommended for you' })).toBeVisible();
    await expect(page.getByText(/set LLM_API_KEY/i)).toBeVisible();
    // The loading sentence is gone once the request has settled.
    await expect(page.getByText(/looking for books you might like/i)).toHaveCount(0);
});
