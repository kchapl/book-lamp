import { expect, test } from '@playwright/test';
import { resetAndSeed } from './seed';

test.beforeEach(async ({ request }) => {
    await resetAndSeed(request);
});

const LABELS = ['Home', 'Reading Log', 'Reading History', 'Reading List', 'Dashboard'];

test('main navigation shows the agreed order, labels and paths', async ({ page }) => {
    await page.goto('/');

    const links = page.locator('nav[aria-label="Primary"] .nav-links a');
    await expect(links).toHaveText(LABELS);
    await expect(links.nth(0)).toHaveAttribute('href', '/');
    await expect(links.nth(1)).toHaveAttribute('href', '/books');
    await expect(links.nth(2)).toHaveAttribute('href', '/history');
    await expect(links.nth(3)).toHaveAttribute('href', '/reading-list');
    await expect(links.nth(4)).toHaveAttribute('href', '/dashboard');

    await page.goto('/history');
    await expect(page.getByRole('link', { name: 'Reading History' })).toHaveAttribute('aria-current', 'page');
});

test('mobile menu shows the same order and labels', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/');

    await page.locator('.mobile-menu-toggle').click();

    const links = page.locator('nav[aria-label="Primary"] .nav-links.nav-open a');
    await expect(links).toHaveText(LABELS);
});
