/**
 * The Book card in My Books.
 *
 * One card per Book, with the verdict on the cover: stars for a finished and
 * rated Reading, the Abandoned badge for a stopped one, the status badge while a
 * Reading is open. The sentence under the hairline says the same thing in
 * plainer words, and a Book with several attempts says so beside the duration.
 */
import React from 'react';
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import BookCard from '../BookCard';
import type { Book } from '../../types';

const renderCard = (book: Book) =>
    render(
        <MemoryRouter>
            <BookCard book={book} />
        </MemoryRouter>
    );

const book = (overrides: Partial<Book> = {}): Book => ({
    id: 10,
    title: 'Dune',
    author: 'Frank Herbert',
    bisac_category: 'Fiction / Science Fiction',
    latest_status: 'Completed',
    ...overrides,
});

describe('BookCard', () => {
    it('is one card per Book, carrying its title, author and category', () => {
        renderCard(book());

        expect(screen.getByRole('heading', { name: 'Dune' })).toBeTruthy();
        expect(screen.getByText('Frank Herbert')).toBeTruthy();
        // Only the major category is shown, as the collection filters by it.
        expect(screen.getByText('Fiction')).toBeTruthy();
    });

    it('links to the Book', () => {
        const { container } = renderCard(book());

        expect(container.querySelector('.book-card')?.getAttribute('href')).toBe('/books/10');
    });

    it('stars a finished Reading that was rated, and says how long it took', () => {
        const { container } = renderCard(
            book({
                current_reading: {
                    id: 5,
                    status: 'Completed',
                    rating: 4,
                    start_date: '2024-03-01',
                    end_date: '2024-03-20',
                },
            })
        );

        expect(container.querySelector('.reading-stars')?.textContent).toBe('★★★★☆');
        expect(screen.getByText('Finished 20 Mar 2024')).toBeTruthy();
        expect(screen.getByText('20 days')).toBeTruthy();
    });

    it('badges an abandoned Reading and says it stopped', () => {
        const { container } = renderCard(
            book({
                latest_status: 'Abandoned',
                current_reading: {
                    id: 5,
                    status: 'Abandoned',
                    start_date: '2024-01-01',
                    end_date: '2024-01-16',
                },
            })
        );

        expect(container.querySelector('.book-card-outcome .status-badge')?.textContent).toBe(
            'Abandoned'
        );
        expect(screen.getByText('Stopped 16 Jan 2024')).toBeTruthy();
    });

    it('badges an open Reading as In Progress and measures it so far', () => {
        const { container } = renderCard(
            book({
                latest_status: 'In Progress',
                current_reading: {
                    id: 5,
                    status: 'In Progress',
                    start_date: '2024-05-01',
                },
            })
        );

        expect(container.querySelector('.book-card-outcome .status-badge')?.textContent).toBe(
            'In Progress'
        );
        expect(screen.getByText('Reading since 1 May 2024')).toBeTruthy();
        // The count runs to today, so only its shape is pinned here.
        expect(container.querySelector('.duration-badge')?.textContent).toMatch(/^\d+ days? so far$/);
    });

    it('says a Book holds more than one attempt, and stays quiet about a single one', () => {
        const { container: twice } = renderCard(
            book({
                reading_count: 2,
                current_reading: {
                    id: 5,
                    status: 'In Progress',
                    start_date: '2024-05-01',
                },
            })
        );

        expect(twice.textContent).toContain('2 readings');

        const { container: once } = renderCard(
            book({
                reading_count: 1,
                current_reading: {
                    id: 5,
                    status: 'In Progress',
                    start_date: '2024-05-01',
                },
            })
        );

        expect(once.textContent).not.toContain('1 readings');
    });
});
