/**
 * PROTOTYPE — throwaway. Books variant A: "Exhibit grid".
 *
 * The wall of exhibits My Books has today, each card split into two zones: what
 * the Book is (title, author, category) above the rule, and where the reader
 * stands with it (condition, duration, how the current Reading ended) below it.
 * A Book with more than one Reading says so, rather than showing only the last.
 */
import React from 'react';
import { Link } from 'react-router-dom';
import { statusClass } from '../../utils/status';
import { CategoryBadge, Cover, Lead } from './atoms';
import {
    categoryOf,
    currentReadings,
    durationDays,
    durationLabel,
    outcomeSentence,
    readingCounts,
    readingsLabel,
} from './labels';
import type { BookSurfaceProps } from './types';

export const ShelfBooks: React.FC<BookSurfaceProps> = ({ books, history }) => {
    const current = currentReadings(history);
    const counts = readingCounts(history);

    return (
        <section className="pt-a-books">
            <Lead>One exhibit per book — what it is, then where you stand with it.</Lead>

            <div className="exhibit-grid">
                {books.map((book) => {
                    const reading = current.get(book.id);
                    const days = durationDays(reading?.start_date, reading?.end_date);
                    const repeats = readingsLabel(counts.get(book.id) ?? 0);

                    return (
                        <Link key={book.id} to={`/books/${book.id}`} className="exhibit pt-a-card">
                            <div className="exhibit-plinth">
                                <Cover book={book} size="lg" />
                            </div>

                            <div className="exhibit-placard">
                                {/* What the book is. */}
                                <h2 className="exhibit-title">{book.title}</h2>
                                <p className="exhibit-author">{book.author || 'Unknown author'}</p>
                                <div className="pt-a-book-meta">
                                    <CategoryBadge category={categoryOf(book)} />
                                </div>

                                {/* Where the reader stands with it. */}
                                <div className="pt-a-reading">
                                    <div className="pt-a-reading-head">
                                        <span className={`status-badge ${statusClass(book.latest_status)}`}>
                                            {book.latest_status}
                                        </span>
                                        {days !== null && (
                                            <span className="pt-duration">{durationLabel(days)}</span>
                                        )}
                                        {repeats && <span className="pt-duration">{repeats}</span>}
                                    </div>

                                    <p className="pt-a-outcome">{outcomeSentence(reading)}</p>
                                </div>
                            </div>
                        </Link>
                    );
                })}
            </div>
        </section>
    );
};
