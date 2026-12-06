/**
 * PROTOTYPE — throwaway. Books variant C: "Corner strip".
 *
 * Issue #433's first idea taken literally: the stars, or the stopped badge, or
 * the reading marker sits on the cover itself, in the same corner every time, so
 * a shelf can be read at a glance without reading a chip row.
 *
 * The card keeps the same two zones as the other book cards: the book (title,
 * author, category) above the rule, and where the reader stands with it below.
 */
import React from 'react';
import { Link } from 'react-router-dom';
import { CategoryBadge, Cover, DurationBadge, Lead, Outcome } from './atoms';
import { categoryOf, currentReadings, outcomeSentence, readingCounts, readingsLabel } from './labels';
import type { BookSurfaceProps } from './types';

export const StripBooks: React.FC<BookSurfaceProps> = ({ books, history }) => {
    const current = currentReadings(history);
    const counts = readingCounts(history);

    return (
        <section className="pt-x-books">
            <Lead>One card per book, with the verdict where your eye already is: on the cover.</Lead>

            <div className="pt-x-grid">
                {books.map((book) => {
                    const reading = current.get(book.id);
                    const repeats = readingsLabel(counts.get(book.id) ?? 0);

                    return (
                        <Link key={book.id} to={`/books/${book.id}`} className="pt-x-card">
                            <div className="pt-x-plinth">
                                <Cover book={book} size="lg" />
                                <span className="pt-x-strip">
                                    <Outcome
                                        status={book.latest_status}
                                        rating={reading?.rating}
                                        showWord
                                    />
                                </span>
                            </div>

                            <div className="pt-x-placard">
                                {/* What the book is. */}
                                <h2 className="pt-x-title">{book.title}</h2>
                                <p className="pt-x-author">{book.author || 'Unknown author'}</p>
                                <div className="pt-x-book-meta">
                                    <CategoryBadge category={categoryOf(book)} />
                                </div>

                                {/* Where the reader stands with it. */}
                                <div className="pt-x-reading">
                                    <p className="pt-x-facts">{outcomeSentence(reading)}</p>

                                    <div className="pt-x-meta">
                                        <DurationBadge
                                            start={reading?.start_date}
                                            end={reading?.end_date}
                                            open={book.latest_status === 'In Progress'}
                                        />
                                        {repeats && <span className="pt-duration">{repeats}</span>}
                                    </div>
                                </div>
                            </div>
                        </Link>
                    );
                })}
            </div>
        </section>
    );
};
