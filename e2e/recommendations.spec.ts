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

test('a recommendation can be added to the reading list', async ({ page }) => {
    // The provider is a live call, so the answer is supplied here; adding the
    // Book is the real journey and uses the app's own create path.
    await page.route('**/api/books/lookup**', (route) =>
        route.fulfill({
            json: {
                title: 'The Kraken Wakes',
                authors: ['John Wyndham'],
                isbn13: '9780722180976',
                publisher: 'Michael Joseph',
            },
        })
    );
    await page.route('**/api/recommendations', (route) =>
        route.fulfill({
            json: {
                state: 'ok',
                recommendations: [
                    {
                        id: 1,
                        title: 'The Kraken Wakes',
                        author: 'John Wyndham',
                        isbn13: '9780722180976',
                        justification: 'You rated another Wyndham novel five stars.',
                    },
                ],
            },
        })
    );

    await page.goto('/');

    await expect(page.getByText('The Kraken Wakes')).toBeVisible();
    await page.getByRole('button', { name: 'Add to Reading List' }).click();
    await expect(page.getByText('Added to your reading list.')).toBeVisible();

    await page.goto('/reading-list');
    await expect(page.getByText('The Kraken Wakes')).toBeVisible();
    await expect(page.getByText('John Wyndham')).toBeVisible();
});
