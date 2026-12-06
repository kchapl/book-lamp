/**
 * A Book as one card in My Books.
 *
 * Issue #433's first idea taken literally: the stars, or the Abandoned badge, or
 * the open Reading's badge sits on the cover itself, in the same corner every
 * time, so a shelf can be read at a glance without scanning a chip row.
 *
 * The card keeps two zones. The Book — title, author, category — sits above a
 * hairline; the reader's standing with it sits below: how its current Reading
 * ended, how long it took, and how many attempts the Book has gathered. A Book
 * with several Readings is still one card: the card is about the Book.
 */
import React from 'react';
import { Link } from 'react-router-dom';
import type { Book } from '../types';
import { outcomeSentence, readingCountLabel } from '../utils/readings';
import { IN_PROGRESS_STATUS } from '../utils/status';
import { DurationBadge, Outcome } from './ReadingOutcome';

/**
 * A Book's category as a label.
 *
 * The list endpoint carries the raw value and the detail endpoint the derived
 * label, so both are accepted; only the first segment of a full value
 * ("Fiction / Fantasy") is shown, which is what the collection's filter counts by.
 */
function categoryOf(book: Book): string | undefined {
    const label = book.bisac_category_label || book.bisac_category?.split('/')[0];
    const trimmed = label?.trim();
    return trimmed || undefined;
}

const BookCard: React.FC<{ book: Book }> = ({ book }) => {
    const reading = book.current_reading;
    const outcome = reading?.status ?? book.latest_status;
    const open = outcome === IN_PROGRESS_STATUS;
    const category = categoryOf(book);
    const repeats = readingCountLabel(book.reading_count ?? 0);
    const cover = book.cover_url || book.thumbnail_url;

    return (
        <Link to={`/books/${book.id}`} className="book-card">
            <div className="book-card-plinth">
                {cover ? (
                    <img className="book-card-cover" src={cover} alt="" loading="lazy" />
                ) : (
                    <span className="book-card-cover-placeholder" aria-hidden="true">
                        📖
                    </span>
                )}
                <span className="book-card-outcome">
                    <Outcome status={outcome} rating={reading?.rating} />
                </span>
            </div>

            <div className="book-card-placard">
                <div className="book-card-book">
                    <h2 className="book-card-title">{book.title}</h2>
                    <p className="book-card-author">{book.author || 'Unknown author'}</p>
                    {category && <span className="category-badge">{category}</span>}
                </div>

                <div className="book-card-reading">
                    <p className="book-card-facts">{outcomeSentence(reading)}</p>
                    <div className="book-card-meta">
                        <DurationBadge
                            start={reading?.start_date}
                            end={reading?.end_date}
                            open={open}
                        />
                        {repeats && <span className="duration-badge">{repeats}</span>}
                    </div>
                </div>
            </div>
        </Link>
    );
};

export default BookCard;
