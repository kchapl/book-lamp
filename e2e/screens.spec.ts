import { expect, test } from '@playwright/test';
import { expectScreenshot } from './helpers';
import { resetAndSeed } from './seed';

test.beforeEach(async ({ request }) => {
    await resetAndSeed(request);
});

test('home', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Your books.' })).toBeVisible();
    await expectScreenshot(page, 'home.png');
});

test('collection', async ({ page }) => {
    await page.goto('/books');
    // My Books carries the Books with a Reading Status; the two unread Books
    // in the seed belong to the Reading List instead.
    await expect(page.locator('.book-card')).toHaveCount(3);
    await expectScreenshot(page, 'books.png');
});

test('book detail', async ({ page }) => {
    await page.goto('/books/2');
    await expect(page.getByRole('heading', { name: 'The Dispossessed' })).toBeVisible();
    await expectScreenshot(page, 'book-detail.png');
});

test('reading list', async ({ page }) => {
    await page.goto('/reading-list');
    await expect(page.locator('.reading-list-item')).toHaveCount(2);
    await expectScreenshot(page, 'reading-list.png');
});

test('add a book', async ({ page }) => {
    await page.goto('/books/new');
    // The ISBN capture is the first block, because typing or scanning one is the
    // cheapest way to identify a Book.
    await expect(page.locator('.isbn-section')).toBeVisible();
    await expectScreenshot(page, 'add-book.png');
});

test('dashboard', async ({ page }) => {
    await page.goto('/dashboard');
    await expect(page.getByRole('heading', { name: 'Your reading at a glance' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Currently reading' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Most-read authors' })).toBeVisible();
    await expectScreenshot(page, 'dashboard.png');
});

test('dashboard on a phone', async ({ page }) => {
    // The seed carries single-digit status counts; the reader who reported the
    // broken board had 258 completed Books. Scale the counts so the layout is
    // tested against the number that broke it, without creating 258 Books.
    await page.route('**/api/dashboard', async (route) => {
        const response = await route.fetch();
        const stats = await response.json();
        stats.status_counts = { Completed: 258, 'In Progress': 3, Abandoned: 5 };
        await route.fulfill({ response, json: stats });
    });

    await page.setViewportSize({ width: 413, height: 890 });
    await page.goto('/dashboard');
    await expect(page.getByRole('heading', { name: 'Your reading at a glance' })).toBeVisible();

    // The status board used to keep two columns at this width, where a label and
    // a three-digit count could not fit side by side and the count spilled out
    // of its card. Every card must contain its own content.
    const overflowing = await page.locator('.status-card').evaluateAll((cards) =>
        cards.some((card) => card.scrollWidth > card.clientWidth + 1)
    );
    expect(overflowing).toBe(false);

    await expectScreenshot(page, 'dashboard-phone.png');
});
