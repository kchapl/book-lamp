import { expect, test } from '@playwright/test';
import { fillField } from './helpers';
import { resetAndSeed } from './seed';

test.beforeEach(async ({ request }) => {
    await resetAndSeed(request);
});

test('adds a Book through the ISBN lookup', async ({ page }) => {
    await page.goto('/books/new');

    await fillField(page, 'isbn', '9780000000000');
    await page.getByText('Lookup ISBN', { exact: true }).click();

    // The lookup answers on a card in the ISBN section, where the reader is
    // looking, rather than filling a form further down the page.
    const card = page.locator('.isbn-section .lookup-card');
    await expect(card).toBeVisible();
    await expect(card.getByRole('heading', { name: 'Test Book' })).toBeVisible();
    await expect(card.getByText('Test Author')).toBeVisible();
    await expect(card.getByText(/9780000000000/)).toBeVisible();
    await expect(page.locator('.add-book-form')).toHaveCount(0);

    await card.getByText('Add this book', { exact: true }).click();

    // The seeded store holds five Books, so the new one is the sixth.
    await expect(page).toHaveURL(/\/books\/6$/);
    await expect(page.getByRole('heading', { name: 'Test Book' })).toBeVisible();
});

test('the card hands its details to the form when the reader edits them', async ({ page }) => {
    await page.goto('/books/new');

    await fillField(page, 'isbn', '9780000000000');
    await page.getByText('Lookup ISBN', { exact: true }).click();
    await expect(page.locator('.lookup-card')).toBeVisible();

    await page.getByText('Edit details', { exact: true }).click();

    await expect(page.locator('.add-book-form')).toBeVisible();
    await expect(page.locator('#title input')).toHaveValue('Test Book');
    await expect(page.locator('#author-0 input')).toHaveValue('Test Author');
    await expect(page.locator('.lookup-card')).toHaveCount(0);
});
