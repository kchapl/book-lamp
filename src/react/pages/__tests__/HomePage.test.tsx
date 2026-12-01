/**
 * What the home page says about recommendations.
 *
 * The section used to render a recommendation as if it were a Book, so its link
 * went to `/books/266` — a recommendation id, not a Book — and the reason it was
 * suggested was never shown. When the list was empty the section said nothing at
 * all, which read as a page that had not finished loading.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import HomePage from '../HomePage';
import { AppContext, type AppContextType } from '../../App';
import { getRecommendations } from '../../services/api';

vi.mock('../../services/api', () => ({
    getRecommendations: vi.fn(),
}));

const recommendations = vi.mocked(getRecommendations);

const renderPage = () =>
    render(
        <AppContext.Provider
            value={
                {
                    theme: 'system',
                    setTheme: () => {},
                    isAuthorized: true,
                    setIsAuthorized: () => {},
                    googleClientId: null,
                    syncStatus: 'ok',
                    logoutUser: async () => {},
                } satisfies AppContextType
            }
        >
            <MemoryRouter>
                <HomePage />
            </MemoryRouter>
        </AppContext.Provider>
    );

beforeEach(() => {
    vi.clearAllMocks();
});

describe('HomePage recommendations', () => {
    it('shows the title, author, ISBN and reason of each suggestion', async () => {
        recommendations.mockResolvedValue({
            state: 'ok',
            recommendations: [
                {
                    id: 266,
                    title: 'Piranesi',
                    author: 'Susanna Clarke',
                    isbn13: '9781635575637',
                    justification: 'You rated Jonathan Strange & Mr Norrell five stars.',
                    book_id: null,
                },
            ],
        });

        renderPage();

        expect(await screen.findByText('Piranesi')).toBeInTheDocument();
        expect(screen.getByText('Susanna Clarke')).toBeInTheDocument();
        expect(screen.getByText(/9781635575637/)).toBeInTheDocument();
        expect(
            screen.getByText(/You rated Jonathan Strange & Mr Norrell five stars/)
        ).toBeInTheDocument();
    });

    it('links a suggestion only when its Book is already in the collection', async () => {
        recommendations.mockResolvedValue({
            state: 'ok',
            recommendations: [
                {
                    id: 266,
                    title: 'Piranesi',
                    author: 'Susanna Clarke',
                    isbn13: '9781635575637',
                    justification: 'A house that is not a house.',
                    book_id: 249,
                },
                {
                    id: 267,
                    title: 'A Book They Do Not Have',
                    author: 'Someone Else',
                    isbn13: '9780306406157',
                    justification: 'It shares a mood.',
                    book_id: null,
                },
            ],
        });

        const { container } = renderPage();

        await screen.findByText('Piranesi');
        const links = Array.from(container.querySelectorAll('a.recommendation-card'));
        expect(links).toHaveLength(1);
        expect(links[0].getAttribute('href')).toBe('/books/249');
        // A suggestion with no Book has no page to send the reader to.
        expect(container.querySelectorAll('article.recommendation-card')).toHaveLength(1);
    });

    it.each([
        [
            'not_configured',
            /set LLM_API_KEY/i,
        ],
        [
            'no_liked_books',
            /Completed Readings rated 4 or more/i,
        ],
        ['failed', /could not be suggested this time/i],
    ] as const)('explains the empty list when the state is %s', async (state, copy) => {
        recommendations.mockResolvedValue({ state, recommendations: [] });

        renderPage();

        expect(await screen.findByText(copy)).toBeInTheDocument();
    });

    it('says it is looking while the refresh runs', async () => {
        // The refresh can take seconds; an unlabelled skeleton reads as hung.
        recommendations.mockImplementation(() => new Promise(() => {}));

        renderPage();

        expect(await screen.findByText(/looking for books you might like/i)).toBeInTheDocument();
    });

    it('reports a request that failed outright', async () => {
        recommendations.mockRejectedValue(new Error('HTTP 500'));

        renderPage();

        expect(await screen.findByText(/failed to load recommendations/i)).toBeInTheDocument();
    });
});
