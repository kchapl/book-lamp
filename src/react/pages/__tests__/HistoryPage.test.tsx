/**
 * Readings, the Reading History as a ledger.
 *
 * The Reading History is one line per Reading, not one block per Book: a Book
 * read twice has two lines here, because this surface is about what happened. In
 * date order the lines are filed under the month they happened in; the other sorts
 * are left unheaded so a month does not reappear as a heading each time it comes
 * round.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import HistoryPage from '../HistoryPage';
import { getHistory } from '../../services/api';
import type { Reading } from '../../types';

vi.mock('../../services/api', () => ({
    getHistory: vi.fn(),
}));

const history = vi.mocked(getHistory);

/** A Reading as the API returns it, with only what a test cares about set. */
function reading(overrides: Partial<Reading> & { id: number; book_id: number }): Reading {
    return {
        status: 'Completed',
        start_date: '2024-01-01',
        ...overrides,
    };
}

/** A history response carrying no filters, as the page only renders the history. */
const response = (records: Reading[]) => ({
    history: records,
    statuses: [],
    filters: { status: '', min_rating: 0, year: '', sort: 'date_desc' },
});

const renderAt = (path = '/history') =>
    render(
        <MemoryRouter initialEntries={[path]}>
            <HistoryPage />
        </MemoryRouter>
    );

const rows = (container: HTMLElement) => [...container.querySelectorAll('.ledger-row')];

const headings = (container: HTMLElement) =>
    [...container.querySelectorAll('.ledger-heading')].map((heading) => heading.textContent);

beforeEach(() => {
    vi.clearAllMocks();
});

describe('Readings ledger', () => {
    it('draws one line per Reading, even when one Book has two', async () => {
        history.mockResolvedValue(
            response([
                reading({ id: 1, book_id: 10, book_title: 'Dune', end_date: '2024-04-12' }),
                reading({ id: 2, book_id: 10, book_title: 'Dune', end_date: '2024-01-10' }),
            ])
        );

        const { container } = renderAt();

        await waitFor(() => expect(rows(container)).toHaveLength(2));
        expect(rows(container).map((row) => row.querySelector('.ledger-title')?.textContent)).toEqual([
            'Dune',
            'Dune',
        ]);
    });

    it('files each Reading under the month it happened in, keeping the API order', async () => {
        history.mockResolvedValue(
            response([
                reading({ id: 1, book_id: 10, book_title: 'Dune', end_date: '2024-04-12' }),
                reading({ id: 2, book_id: 11, book_title: 'Piranesi', end_date: '2024-03-20' }),
            ])
        );

        const { container } = renderAt();

        await waitFor(() => expect(headings(container)).toEqual(['April 2024', 'March 2024']));
        expect(
            rows(container).map((row) => row.querySelector('.ledger-title')?.textContent)
        ).toEqual(['Dune', 'Piranesi']);
    });

    it('leaves the month headings off a sort that is not by date', async () => {
        history.mockResolvedValue(
            response([
                reading({ id: 1, book_id: 10, book_title: 'Dune', end_date: '2024-04-12' }),
                reading({ id: 2, book_id: 11, book_title: 'Piranesi', end_date: '2024-03-20' }),
            ])
        );

        const { container } = renderAt('/history?sort=title');

        await waitFor(() => expect(rows(container)).toHaveLength(2));
        expect(headings(container)).toEqual([]);
    });

    it('says a date as day, month, year', async () => {
        history.mockResolvedValue(
            response([
                reading({ id: 1, book_id: 10, book_title: 'Dune', start_date: '2024-03-01', end_date: '2024-03-20' }),
            ])
        );

        const { container } = renderAt();

        await waitFor(() => expect(container.querySelector('.ledger-date')?.textContent).toBe('20 Mar 2024'));
        expect(container.querySelector('.ledger-span')?.textContent).toContain('started 1 Mar 2024');
    });

    it('stars a finished Reading that was rated', async () => {
        history.mockResolvedValue(
            response([reading({ id: 1, book_id: 10, book_title: 'Dune', rating: 4, end_date: '2024-03-20' })])
        );

        const { container } = renderAt();

        await waitFor(() => expect(container.querySelector('.reading-stars')).not.toBeNull());
        const stars = container.querySelector('.reading-stars') as HTMLElement;
        expect(stars.textContent).toBe('★★★★☆');
        expect(stars.getAttribute('aria-label')).toBe('4 out of 5 stars');
    });

    it("badges an abandoned Reading and an open one in the app's words", async () => {
        history.mockResolvedValue(
            response([
                reading({ id: 1, book_id: 10, book_title: 'Dune', status: 'Abandoned', end_date: '2024-02-16' }),
                reading({ id: 2, book_id: 11, book_title: 'Piranesi', status: 'In Progress', end_date: undefined }),
            ])
        );

        const { container } = renderAt();

        await waitFor(() =>
            expect(
                [...container.querySelectorAll('.ledger-verdict .status-badge')].map(
                    (badge) => badge.textContent
                )
            ).toEqual(['Abandoned', 'In Progress'])
        );
    });

    it('says how long a Reading took, and that an open one is still running', async () => {
        history.mockResolvedValue(
            response([
                reading({ id: 1, book_id: 10, book_title: 'Dune', start_date: '2024-03-01', end_date: '2024-03-20' }),
                reading({ id: 2, book_id: 11, book_title: 'Piranesi', status: 'In Progress', start_date: '2024-03-01' }),
            ])
        );

        const { container } = renderAt();

        await waitFor(() => expect(container.querySelectorAll('.duration-badge')).toHaveLength(2));
        const durations = [...container.querySelectorAll('.duration-badge')].map(
            (badge) => badge.textContent
        );
        expect(durations[0]).toBe('20 days');
        expect(durations[1]).toContain(' so far');
    });

    it('carries no cover and no category on a line', async () => {
        history.mockResolvedValue(
            response([reading({ id: 1, book_id: 10, book_title: 'Dune', end_date: '2024-03-20' })])
        );

        const { container } = renderAt();

        await waitFor(() => expect(rows(container)).toHaveLength(1));
        expect(container.querySelector('.exhibit')).toBeNull();
        expect(container.querySelector('.category-badge')).toBeNull();
    });

    it('keeps the note a Reading carries', async () => {
        history.mockResolvedValue(
            response([
                reading({
                    id: 1,
                    book_id: 10,
                    book_title: 'Dune',
                    end_date: '2024-03-20',
                    notes: 'Read it on the train.',
                }),
            ])
        );

        const { container } = renderAt();

        await waitFor(() =>
            expect(container.querySelector('.ledger-notes')?.textContent).toBe('Read it on the train.')
        );
    });

    it('links the line to its Book', async () => {
        history.mockResolvedValue(
            response([reading({ id: 1, book_id: 10, book_title: 'Dune', end_date: '2024-03-20' })])
        );

        const { container } = renderAt();

        await waitFor(() =>
            expect(container.querySelector('.ledger-title')?.getAttribute('href')).toBe('/books/10')
        );
    });
});
