import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import StatsPage from '../StatsPage';
import { getStats, getBooks } from '../../services/api';

vi.mock('../../services/api', () => ({
    getStats: vi.fn(),
    getBooks: vi.fn(),
}));

const mockStats = {
    total_books: 6,
    total_authors: 4,
    total_records: 12,
    avg_rating: 4.2,
    status_counts: { Completed: 6, 'In Progress': 2, Abandoned: 2 },
    rating_distribution: [
        [5, 3],
        [4, 2],
        [3, 1],
        [2, 0],
        [1, 0],
    ],
    top_authors: [{ name: 'Ursula K. Le Guin', count: 3 }],
    top_publishers: [{ name: 'Penguin', count: 2 }],
    category_distribution: [],
    max_category_count: 1,
    yearly_counts: [['2024', 6]] as [string, number][],
    max_year_count: 6,
    monthly_counts: [{ index: 3, name: 'Mar', count: 6 }],
    max_month_count: 6,
    total_pages_read: 1800,
    avg_pages_per_book: 300,
    avg_reading_time_days: 14,
    total_reading_days: 84,
    books_this_year: 6,
    yearly_goal: null,
    format_distribution: [],
    language_distribution: [],
    top_series: [],
    category_details: [],
    year_comparison: { current_year: 2024, previous_year: 0, percentage_change: 100 },
    reading_pace_monthly: 0.5,
    reading_pace_annualised: 6,
    last_record_date: '2024-03-10',
};

const renderPage = () =>
    render(
        <MemoryRouter>
            <StatsPage />
        </MemoryRouter>
    );

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(getStats).mockResolvedValue(mockStats as never);
    vi.mocked(getBooks).mockResolvedValue({ books: [] } as never);
});

describe('StatsPage reading-status board', () => {
    it('computes status shares against every status, not just completed books', async () => {
        renderPage();

        // 6 completed, 2 in progress, 2 abandoned => 10 books carry a status.
        // Completed is 60% and In Progress is 20%; both must reflect that.
        await waitFor(() => {
            expect(screen.getByText('Completed')).toBeInTheDocument();
        });
        expect(screen.getByText('60%')).toBeInTheDocument();
        // In Progress and Abandoned are both 2 of 10 books.
        expect(screen.getAllByText('20%')).toHaveLength(2);
    });

    it('states when the reading history was last updated instead of implying a live feed', async () => {
        renderPage();

        const asOf = await screen.findByTitle(/most recent reading/i);
        expect(asOf).toHaveTextContent(/Last entry/);
        expect(asOf).toHaveTextContent(/2024/);
        expect(screen.queryByText(/streak/i)).not.toBeInTheDocument();
    });

    it('links a series in the dashboard panel to its series page', async () => {
        vi.mocked(getStats).mockResolvedValue({
            ...mockStats,
            top_series: [{ name: 'The Expanse', count: 3, books: [] }],
        } as never);

        renderPage();

        const link = await screen.findByRole('link', { name: 'The Expanse' });
        expect(link).toHaveAttribute('href', '/series/The%20Expanse');
    });

    it('shows the books currently in progress under Currently reading', async () => {
        vi.mocked(getBooks).mockResolvedValue({
            books: [
                {
                    id: 1,
                    title: 'The Dispossessed',
                    subtitle: 'An Ambiguous Utopia',
                    author: 'A Reading Author',
                },
            ],
        } as never);

        renderPage();

        await waitFor(() => {
            expect(screen.getByText('The Dispossessed')).toBeInTheDocument();
        });
        expect(screen.getByRole('heading', { name: 'Currently reading' })).toBeInTheDocument();
        expect(screen.getByText('An Ambiguous Utopia')).toHaveClass('current-reading-subtitle');
        expect(screen.getByText('A Reading Author')).toBeInTheDocument();
    });

    it('links an author and a publisher with the same spelling the Book page uses', async () => {
        renderPage();

        // The old ad-hoc spelling kept the dot in "K." and produced a page the
        // server could not find.
        expect(await screen.findByRole('link', { name: 'Ursula K. Le Guin' })).toHaveAttribute(
            'href',
            '/author/ursula-k-le-guin'
        );
        expect(screen.getByRole('link', { name: 'Penguin' })).toHaveAttribute(
            'href',
            '/publisher/penguin'
        );
    });

    it('keeps the Formats panel on the dashboard when no binding is recorded', async () => {
        renderPage();

        expect(await screen.findByText('Formats')).toBeInTheDocument();
        expect(screen.getByText('No formats recorded yet.')).toBeInTheDocument();
    });

    it('has no Languages panel, even when the payload carries a distribution', async () => {
        vi.mocked(getStats).mockResolvedValue({
            ...mockStats,
            language_distribution: [{ label: 'English', count: 3 }],
            format_distribution: [{ label: 'Paperback', count: 3 }],
        } as never);

        renderPage();

        expect(await screen.findByText('Formats')).toBeInTheDocument();
        expect(screen.queryByText('Languages')).not.toBeInTheDocument();
        expect(screen.queryByText('English')).not.toBeInTheDocument();
    });

    it('states the books-read total the subjects are counted against', async () => {
        vi.mocked(getStats).mockResolvedValue({
            ...mockStats,
            total_books: 6,
            category_distribution: [{ label: 'Fiction', count: 4 }],
            category_details: [{ label: 'Fiction', count: 4, subcategories: [] }],
        } as never);

        renderPage();

        const note = await screen.findByText(/books read/);
        expect(note).toHaveTextContent('6 books read');
        expect(note).toHaveTextContent(/counted under every subject/i);
    });

    it('shows an empty state when nothing is in progress', async () => {
        renderPage();

        await waitFor(() => {
            expect(screen.getByText('Nothing in progress')).toBeInTheDocument();
        });
    });

    it('uses plain wording for the dashboard and the status board', async () => {
        renderPage();

        expect(await screen.findByRole('heading', { name: 'Your reading at a glance' })).toBeInTheDocument();
        expect(screen.getByText(/Books without a reading status are not counted here/)).toBeInTheDocument();
        expect(
            screen.queryByText(/reading room|lectern|Every figure below|still on the reading list/i)
        ).not.toBeInTheDocument();
        expect(screen.getByTitle(/most recent reading/i)).toHaveTextContent(/Last entry/);
    });
});
