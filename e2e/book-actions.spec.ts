import { expect, test } from '@playwright/test';
import { resetAndSeed } from './seed';

test.beforeEach(async ({ request }) => {
    await resetAndSeed(request);
});

test('starts a queued Book from its page and keeps its Reading history', async ({ page }) => {
    // The Dispossessed has a Completed Reading and is not on the Reading List.
    await page.goto('/books/2');
    await expect(page.getByRole('heading', { name: 'The Dispossessed' })).toBeVisible();

    const actions = page.locator('.book-actions');
    await expect(actions.getByText('Add to reading list', { exact: true })).toBeVisible();
    await expect(actions.getByText('Start Reading', { exact: true })).toHaveCount(0);
    await expect(actions.getByText('Delete', { exact: true })).toHaveCount(0);

    const queued = page.waitForResponse(
        (response) => response.url().includes('/add-to-reading-list') && response.ok()
    );
    await actions.getByText('Add to reading list', { exact: true }).click();
    await queued;

    await expect(actions.getByText('Start Reading', { exact: true })).toBeVisible();
    await expect(actions.getByText('Remove from reading list', { exact: true })).toBeVisible();

    const started = page.waitForResponse(
        (response) => response.url().includes('/start-reading') && response.ok()
    );
    await actions.getByText('Start Reading', { exact: true }).click();
    await started;

    await expect(actions.getByText('Start Reading', { exact: true })).toHaveCount(0);
    await expect(actions.getByText('Remove from reading list', { exact: true })).toHaveCount(0);
    await expect(actions.getByText('Add to reading list', { exact: true })).toHaveCount(0);

    // The earlier Completed Reading stays beside the new open Reading.
    const history = page.locator('.records-list');
    await expect(history.getByText('2024-03-01 → 2024-03-20')).toBeVisible();
    await expect(history.getByText('In Progress', { exact: true })).toBeVisible();
});

test('removes a queued Book from the Reading List without deleting the Book', async ({ page }) => {
    // Piranesi is on the Reading List and has no Readings.
    await page.goto('/books/1');
    await expect(page.getByRole('heading', { name: 'Piranesi' })).toBeVisible();

    const actions = page.locator('.book-actions');
    await expect(actions.getByText('Start Reading', { exact: true })).toBeVisible();
    await expect(actions.getByText('Remove from reading list', { exact: true })).toBeVisible();

    const removed = page.waitForResponse(
        (response) => response.url().includes('/reading-list/remove/') && response.ok()
    );
    await actions.getByText('Remove from reading list', { exact: true }).click();
    await removed;

    await expect(actions.getByText('Add to reading list', { exact: true })).toBeVisible();
    await expect(actions.getByText('Start Reading', { exact: true })).toHaveCount(0);
    await expect(page.getByRole('heading', { name: 'Piranesi' })).toBeVisible();
});

test('offers only Edit for a Book that is already in progress', async ({ page }) => {
    // The Final Empire is seeded with an open Reading, so it offers no queue action.
    await page.goto('/books/4');
    await expect(page.getByRole('heading', { name: 'The Final Empire' })).toBeVisible();

    const actions = page.locator('.book-actions');
    await expect(actions.getByText('Edit', { exact: true })).toBeVisible();
    await expect(actions.getByText('Start Reading', { exact: true })).toHaveCount(0);
    await expect(actions.getByText('Add to reading list', { exact: true })).toHaveCount(0);
    await expect(actions.getByText('Remove from reading list', { exact: true })).toHaveCount(0);
    await expect(actions.getByText('Delete', { exact: true })).toHaveCount(0);
});
