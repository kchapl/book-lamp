import { expect, test } from '@playwright/test';
import { choose } from './helpers';
import { resetAndSeed } from './seed';

test.beforeEach(async ({ request }) => {
    await resetAndSeed(request);
});

test('lists every Reading under its month, and narrows the ledger', async ({ page }) => {
    await page.goto('/history');

    const dates = page.locator('.ledger-date');
    const titles = page.locator('.ledger-title');

    // Newest first: the open Reading started in May, then April's and March's
    // finished ones. The month heading comes from the day the line sits under.
    await expect(page.locator('.ledger-heading')).toHaveText([
        'May 2024',
        'April 2024',
        'March 2024',
    ]);
    await expect(titles).toHaveText(['The Final Empire', 'Project Hail Mary', 'The Dispossessed']);
    await expect(dates).toHaveText(['1 May 2024', '12 Apr 2024', '20 Mar 2024']);

    // Issue #433: the verdict column carries stars or the status badge, and the
    // duration beside it.
    await expect(page.locator('.ledger-verdict .status-badge')).toHaveText(['In Progress']);
    await expect(page.locator('.ledger-verdict .reading-stars')).toHaveText(['★★★★☆', '★★★★★']);
    await expect(page.locator('.ledger-verdict .duration-badge').first()).toContainText('so far');

    // A line is one Reading: no cover and no category, which belong to the Book.
    await expect(page.locator('.history-page .exhibit')).toHaveCount(0);
    await expect(page.locator('.history-page .category-badge')).toHaveCount(0);

    await choose(page, 'history-status', 'Completed');
    await expect(page).toHaveURL(/status=Completed/);
    await expect(titles).toHaveText(['Project Hail Mary', 'The Dispossessed']);
    // Without the open Reading, May has nothing left to head.
    await expect(page.locator('.ledger-heading')).toHaveText(['April 2024', 'March 2024']);

    await choose(page, 'history-rating', '5 Stars');
    await expect(page).toHaveURL(/min_rating=5/);
    await expect(titles).toHaveText(['The Dispossessed']);

    await page.getByText('Clear Filters', { exact: true }).click();
    await expect(page).toHaveURL(/\/history$/);

    await choose(page, 'history-sort', 'Oldest First');
    await expect(page).toHaveURL(/sort=date_asc/);
    await expect(titles).toHaveText(['The Dispossessed', 'Project Hail Mary', 'The Final Empire']);
});
