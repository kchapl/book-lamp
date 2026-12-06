/**
 * PROTOTYPE — throwaway. Variant C: "Index & Chronicle".
 *
 * My Books drops the covers and becomes an index: a dense table you scan rather
 * than a wall you browse. History becomes a chronicle — a dated spine, one entry
 * per Reading written as a sentence.
 */
import React from 'react';
import { Link } from 'react-router-dom';
import type { Book, Reading } from '../../types';
import { statusClass } from '../../utils/status';
import { CategoryBadge, Lead, Outcome } from './atoms';
import {
    anchorDate,
    categoryOf,
    currentReadings,
    dayMonthYear,
    durationDays,
    durationLabel,
    groupedBy,
    outcomeSentence,
    yearOf,
} from './labels';

interface BookSurfaceProps {
    books: Book[];
    history: Reading[];
}

export const IndexBooks: React.FC<BookSurfaceProps> = ({ books, history }) => {
    const current = currentReadings(history);

    return (
        <section className="pt-c-books">
            <Lead>One row per book — the whole collection visible without scrolling ten covers.</Lead>

            <div className="pt-c-index" role="table" aria-label="Books">
                <div className="pt-c-index-head" role="row">
                    <span role="columnheader">Book</span>
                    <span role="columnheader">Category</span>
                    <span role="columnheader">Condition</span>
                    <span role="columnheader">Last outcome</span>
                    <span role="columnheader" className="pt-c-num">
                        Took
                    </span>
                </div>

                {books.map((book) => {
                    const reading = current.get(book.id);
                    const days = durationDays(reading?.start_date, reading?.end_date);
                    const category = categoryOf(book);

                    return (
                        <Link key={book.id} to={`/books/${book.id}`} className="pt-c-index-row" role="row">
                            <span className="pt-c-book" role="cell">
                                <span className="pt-c-book-title">{book.title}</span>
                                <span className="pt-c-book-author">{book.author || 'Unknown author'}</span>
                            </span>
                            <span className="pt-c-category" role="cell">
                                <CategoryBadge category={category} />
                            </span>
                            <span role="cell">
                                <span className={`status-badge ${statusClass(book.latest_status)}`}>
                                    {book.latest_status}
                                </span>
                            </span>
                            <span className="pt-c-outcome" role="cell">
                                {outcomeSentence(reading) ?? '—'}
                            </span>
                            <span className="pt-c-num" role="cell">
                                {days !== null ? durationLabel(days) : '—'}
                            </span>
                        </Link>
                    );
                })}
            </div>
        </section>
    );
};

interface ReadingSurfaceProps {
    history: Reading[];
    books: Book[];
}

export const ChronicleReadings: React.FC<ReadingSurfaceProps> = ({ history, books }) => {
    const categories = new Map<number, string>();
    for (const book of books) {
        const category = categoryOf(book);
        if (category) categories.set(book.id, category);
    }

    const years = groupedBy(history, (reading) => yearOf(anchorDate(reading)));

    return (
        <section className="pt-c-chronicle-page">
            <Lead>One entry per reading, written out in the order it happened.</Lead>

            {years.map((year) => (
                <section key={year.key} className="pt-c-year">
                    <header className="pt-c-year-head">
                        <h2>{year.key}</h2>
                        <p>{year.items.length} {year.items.length === 1 ? 'reading' : 'readings'}</p>
                    </header>

                    <ol className="pt-c-spine">
                        {year.items.map((reading) => {
                            const open = reading.status === 'In Progress';
                            const days = durationDays(reading.start_date, reading.end_date);
                            const title = reading.book_title_main || reading.book_title || 'Unknown Book';
                            const verdict =
                                reading.status === 'Abandoned'
                                    ? 'Stopped'
                                    : reading.status === 'Completed'
                                      ? 'Finished'
                                      : 'Reading';
                            // An open Reading has not taken a length yet, it is
                            // still taking one.
                            const span =
                                days === null
                                    ? null
                                    : open
                                      ? `for ${durationLabel(days)} so far`
                                      : reading.status === 'Abandoned'
                                        ? `after ${durationLabel(days)}`
                                        : `in ${durationLabel(days)}`;

                            return (
                                <li key={reading.id} className={`pt-c-entry${open ? ' is-open' : ''}`}>
                                    <span className="pt-c-date">{dayMonthYear(anchorDate(reading))}</span>

                                    <p className="pt-c-line">
                                        <span className="pt-c-verb">{verdict}</span>{' '}
                                        <Link to={`/books/${reading.book_id}`} className="pt-c-title">
                                            {title}
                                        </Link>{' '}
                                        {span && <span className="pt-c-time">{span}</span>}
                                    </p>

                                    <p className="pt-c-meta">
                                        <span>{reading.book_author || 'Unknown author'}</span>
                                        <CategoryBadge category={categories.get(reading.book_id)} />
                                        <span className="pt-c-start">
                                            started {dayMonthYear(reading.start_date)}
                                        </span>
                                        {/* Finished and Reading are already in the
                                            sentence; the slot only needs filling
                                            when there is a verdict to show. */}
                                        {(reading.status === 'Abandoned' || Boolean(reading.rating)) && (
                                            <Outcome status={reading.status} rating={reading.rating} />
                                        )}
                                    </p>
                                </li>
                            );
                        })}
                    </ol>
                </section>
            ))}
        </section>
    );
};
