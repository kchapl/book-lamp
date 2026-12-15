/**
 * What the home page says about recommendations.
 *
 * Each recommendation states its own reason, can be added to the Reading List,
 * and the section says which empty it is when there is nothing to show.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import HomePage from '../HomePage';
import { AppContext, type AppContextType } from '../../App';
import { createBook, getRecommendations, lookupISBN } from '../../services/api';

vi.mock('../../services/api', () => ({
    getRecommendations: vi.fn(),
    createBook: vi.fn(),
    lookupISBN: vi.fn(),
}));

const recommendations = vi.mocked(getRecommendations);
const create = vi.mocked(createBook);
const lookup = vi.mocked(lookupISBN);

const BUTTON_SELECTOR =
    'md-filled-button, md-filled-tonal-button, md-outlined-button, md-text-button';

/** The Material Web button whose visible label matches. */
const addButton = () =>
    screen.getByText('Add to Reading List').closest(BUTTON_SELECTOR) as HTMLElement;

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

    it('adds a suggestion to the reading list from its card', async () => {
        recommendations.mockResolvedValue({
            state: 'ok',
            recommendations: [
                {
                    id: 266,
                    title: 'Piranesi',
                    author: 'Susanna Clarke',
                    isbn13: '9781635575637',
                    justification: 'A house that is not a house.',
                },
            ],
        });
        lookup.mockResolvedValue({
            id: 0,
            title: 'Piranesi',
            authors: ['Susanna Clarke'],
            isbn13: '9781635575637',
            publisher: 'Bloomsbury',
        });
        create.mockResolvedValue({ id: 249, title: 'Piranesi' });

        renderPage();
        await screen.findByText('Piranesi');

        fireEvent.click(addButton());

        // The ISBN's record is the Book, so the create carries the whole of it
        // rather than the bare title and author the model suggested.
        await waitFor(() =>
            expect(create).toHaveBeenCalledWith({
                title: 'Piranesi',
                authors: ['Susanna Clarke'],
                isbn13: '9781635575637',
                publisher: 'Bloomsbury',
                isbn: '9781635575637',
            })
        );
        expect(await screen.findByText('Added to your reading list.')).toBeInTheDocument();
        expect(screen.queryByText('Add to Reading List')).not.toBeInTheDocument();
    });

    it('adds a suggestion whose ISBN has no record by the ISBN alone', async () => {
        recommendations.mockResolvedValue({
            state: 'ok',
            recommendations: [
                {
                    id: 266,
                    title: 'Piranesi',
                    author: 'Susanna Clarke',
                    isbn13: '9781635575637',
                    justification: 'A house that is not a house.',
                },
            ],
        });
        lookup.mockResolvedValue(null);
        create.mockResolvedValue({ id: 249, title: 'Piranesi' });

        renderPage();
        await screen.findByText('Piranesi');

        fireEvent.click(addButton());

        // The catalogue may already hold the Book, so the ISBN is still sent.
        await waitFor(() => expect(create).toHaveBeenCalledWith({ isbn: '9781635575637' }));
        expect(await screen.findByText('Added to your reading list.')).toBeInTheDocument();
    });

    it('adds a suggestion whose title is a short word', async () => {
        recommendations.mockResolvedValue({
            state: 'ok',
            recommendations: [
                {
                    id: 266,
                    title: 'Us',
                    author: 'David Nicholls',
                    isbn13: '9780340897003',
                    justification: 'You rated another Nicholls novel five stars.',
                },
            ],
        });
        lookup.mockResolvedValue({
            id: 0,
            title: 'Us',
            authors: ['David Nicholls'],
            isbn13: '9780340897003',
        });
        create.mockResolvedValue({ id: 249, title: 'Us' });

        renderPage();
        await screen.findByText('Us');

        fireEvent.click(addButton());

        await waitFor(() => expect(create).toHaveBeenCalled());
        expect(await screen.findByText('Added to your reading list.')).toBeInTheDocument();
    });

    it('does not add a suggestion whose ISBN names a different book', async () => {
        recommendations.mockResolvedValue({
            state: 'ok',
            recommendations: [
                {
                    id: 266,
                    title: 'Piranesi',
                    author: 'Susanna Clarke',
                    isbn13: '9781635575637',
                    justification: 'A house that is not a house.',
                },
            ],
        });
        lookup.mockResolvedValue({
            id: 0,
            title: 'Some Other Book',
            authors: ['Someone Else'],
            isbn13: '9781635575637',
        });

        renderPage();
        await screen.findByText('Piranesi');

        fireEvent.click(addButton());

        expect(await screen.findByRole('alert')).toHaveTextContent(/belongs to a different book/i);
        expect(create).not.toHaveBeenCalled();
    });

    it('tells the reader when a suggestion could not be added', async () => {
        recommendations.mockResolvedValue({
            state: 'ok',
            recommendations: [
                {
                    id: 266,
                    title: 'Piranesi',
                    author: 'Susanna Clarke',
                    isbn13: '9781635575637',
                    justification: 'A house that is not a house.',
                },
            ],
        });
        lookup.mockResolvedValue({
            id: 0,
            title: 'Piranesi',
            authors: ['Susanna Clarke'],
            isbn13: '9781635575637',
        });
        create.mockRejectedValue(new Error('HTTP 500'));

        renderPage();
        await screen.findByText('Piranesi');

        fireEvent.click(addButton());

        expect(await screen.findByRole('alert')).toHaveTextContent(
            /could not add “Piranesi” to your Reading List/i
        );
        // The card stays, so the reader can try again.
        expect(screen.getByText('Add to Reading List')).toBeInTheDocument();
    });

    it.each([
        [
            'not_configured',
            /set LLM_API_KEY/i,
        ],
        [
            'no_liked_books',
            /Completed Readings rated 5 stars/i,
        ],
        ['all_known', /already in your collection/i],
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
