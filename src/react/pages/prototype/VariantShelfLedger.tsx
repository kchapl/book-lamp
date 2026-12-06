/**
 * PROTOTYPE — throwaway. Variant A: "Shelf & Ledger".
 *
 * My Books is a wall of exhibits, each placard carrying the book's one current
 * condition. History is a ledger: one line per Reading, filed under the month it
 * happened in, with the dates in the lead.
 */
import React from 'react';
import { Link } from 'react-router-dom';
import type { Book, Reading } from '../../types';
import { statusClass } from '../../utils/status';
import { CategoryBadge, Cover, DurationBadge, Lead, Outcome } from './atoms';
import {
    anchorDate,
    categoryOf,
    currentReadings,
    dayMonthYear,
    durationDays,
    durationLabel,
    groupedBy,
    monthYear,
    outcomeSentence,
} from './labels';

interface BookSurfaceProps {
    books: Book[];
    /** Every Reading on the page's shelf, for the current outcome of each Book. */
    history: Reading[];
}

export const ShelfBooks: React.FC<BookSurfaceProps> = ({ books, history }) => {
    const current = currentReadings(history);

    return (
        <section className="pt-a-books">
            <Lead>One exhibit per book — what it is, and where you stand with it.</Lead>

            <div className="exhibit-grid">
                {books.map((book) => {
                    const reading = current.get(book.id);
                    const days = durationDays(reading?.start_date, reading?.end_date);
                    const category = categoryOf(book);

                    return (
                        <Link key={book.id} to={`/books/${book.id}`} className="exhibit">
                            <div className="exhibit-plinth">
                                <Cover book={book} size="lg" />
                            </div>
                            <div className="exhibit-placard">
                                <h2 className="exhibit-title">{book.title}</h2>
                                <p className="exhibit-author">{book.author || 'Unknown author'}</p>

                                <div className="exhibit-meta">
                                    <span className={`status-badge ${statusClass(book.latest_status)}`}>
                                        {book.latest_status}
                                    </span>
                                    {days !== null && (
                                        <span className="pt-duration">{durationLabel(days)}</span>
                                    )}
                                    <CategoryBadge category={category} />
                                </div>

                                <p className="pt-a-accession">{outcomeSentence(reading)}</p>
                            </div>
                        </Link>
                    );
                })}
            </div>
        </section>
    );
};

interface ReadingSurfaceProps {
    history: Reading[];
    /** The whole collection, for the categories the Readings do not carry. */
    books: Book[];
}

export const LedgerReadings: React.FC<ReadingSurfaceProps> = ({ history, books }) => {
    const categories = new Map<number, string>();
    for (const book of books) {
        const category = categoryOf(book);
        if (category) categories.set(book.id, category);
    }

    const months = groupedBy(history, (reading) => monthYear(anchorDate(reading)));

    return (
        <section className="pt-a-ledger">
            <Lead>One entry per reading — each start, and how it ended.</Lead>

            {months.map((month) => (
                <section key={month.key} className="pt-a-month">
                    <h2 className="pt-month-heading">{month.key}</h2>

                    <ol className="pt-a-rows">
                        {month.items.map((reading) => {
                            const open = reading.status === 'In Progress';
                            const category = categories.get(reading.book_id);

                            return (
                                <li key={reading.id} className="pt-a-row">
                                    <span className="pt-a-date">{dayMonthYear(anchorDate(reading))}</span>

                                    <span className="pt-a-body">
                                        <Link className="pt-a-title" to={`/books/${reading.book_id}`}>
                                            {reading.book_title_main || reading.book_title || 'Unknown Book'}
                                        </Link>
                                        <span className="pt-a-meta">
                                            <span>{reading.book_author || 'Unknown author'}</span>
                                            <CategoryBadge category={category} />
                                            {/* The date rail already gives the end, so the
                                                row only says where the Reading began. */}
                                            {!open && (
                                                <span className="pt-a-span">
                                                    started {dayMonthYear(reading.start_date)}
                                                </span>
                                            )}
                                        </span>
                                    </span>

                                    <span className="pt-a-verdict">
                                        <Outcome status={reading.status} rating={reading.rating} showWord />
                                        <DurationBadge
                                            start={reading.start_date}
                                            end={reading.end_date}
                                            open={open}
                                        />
                                    </span>
                                </li>
                            );
                        })}
                    </ol>
                </section>
            ))}
        </section>
    );
};
