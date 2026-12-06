/**
 * PROTOTYPE — throwaway. Books variant A: "Exhibit grid".
 *
 * The wall of exhibits My Books has today, each placard carrying the Book's one
 * current condition: the condition chip, how long the current reading took, its
 * category, and the outcome said as a sentence.
 */
import React from 'react';
import { Link } from 'react-router-dom';
import { statusClass } from '../../utils/status';
import { CategoryBadge, Cover, Lead } from './atoms';
import { categoryOf, currentReadings, durationDays, durationLabel, outcomeSentence } from './labels';
import type { BookSurfaceProps } from './types';

export const ShelfBooks: React.FC<BookSurfaceProps> = ({ books, history }) => {
    const current = currentReadings(history);

    return (
        <section className="pt-a-books">
            <Lead>One exhibit per book — what it is, and where you stand with it.</Lead>

            <div className="exhibit-grid">
                {books.map((book) => {
                    const reading = current.get(book.id);
                    const days = durationDays(reading?.start_date, reading?.end_date);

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
                                    <CategoryBadge category={categoryOf(book)} />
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
