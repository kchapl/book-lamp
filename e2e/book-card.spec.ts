import { expect, test, type APIRequestContext } from '@playwright/test';
import { resetAndSeed } from './seed';

test.beforeEach(async ({ request }) => {
    await resetAndSeed(request);
});

/**
 * Create a Book and give it a Reading.
 *
 * A Book reaches My Books by having a Reading Status, so both writes are part of
 * setting the card up.
 */
async function bookWithReading(
    request: APIRequestContext,
    data: Record<string, unknown>,
    reading: Record<string, unknown>
): Promise<{ id: number }> {
    const created = await request.post('/api/books', { data });
    expect(created.ok()).toBeTruthy();
    const book = await created.json();

    const recorded = await request.post(`/api/books/${book.id}/readings`, { data: reading });
    expect(recorded.ok()).toBeTruthy();

    return book;
}

test('a Book card keeps the title whole, and the Book page states its subtitle', async ({
    page,
    request,
}) => {
    const book = await bookWithReading(
        request,
        {
            isbn: '9780306406157',
            title: 'A History of England in 100 Places: From Stonehenge to the Gherkin',
            author: 'David Long',
        },
        { status: 'In Progress', start_date: '2024-06-01' }
    );

    // The card names the Book by its title; the subtitle is the edition's, and
    // the Book's own page is where the whole thing is stated.
    await page.goto('/books');
    const card = page.locator('.book-card').filter({ hasText: 'A History of England in 100 Places' });
    await expect(card.getByRole('heading', { name: 'A History of England in 100 Places' })).toBeVisible();
    await expect(card).not.toContainText('From Stonehenge to the Gherkin');

    await page.goto(`/books/${book.id}`);
    await expect(page.locator('.book-subtitle-heading')).toHaveText(
        'From Stonehenge to the Gherkin'
    );
});

test('a Book card states the Reading outcome on the cover and its length below', async ({
    page,
    request,
}) => {
    await bookWithReading(
        request,
        { isbn: '9780306406157', title: 'A History of England in 100 Places', author: 'David Long' },
        { status: 'Completed', start_date: '2024-06-01', end_date: '2024-06-10', rating: 4 }
    );

    await page.goto('/books');

    const card = page.locator('.book-card').filter({ hasText: 'A History of England in 100 Places' });
    // Issue #433: stars or the status badge live in the same place, on the cover.
    await expect(card.locator('.book-card-outcome')).toHaveText('★★★★☆');
    await expect(card.locator('.book-card-facts')).toHaveText('Finished 10 Jun 2024');
    await expect(card.locator('.duration-badge')).toHaveText(['10 days']);
});

test('a provider-separated subtitle is stored as its own part', async ({ request }) => {
    const created = await request.post('/api/books', {
        data: {
            isbn: '9780241181346',
            title: 'The Spy and the Traitor',
            subtitle: 'The Greatest Espionage Story of the Cold War',
            author: 'Ben Macintyre',
        },
    });
    expect(created.ok()).toBeTruthy();

    const book = await created.json();
    expect(book.title).toBe('The Spy and the Traitor');
    expect(book.subtitle).toBe('The Greatest Espionage Story of the Cold War');
});
