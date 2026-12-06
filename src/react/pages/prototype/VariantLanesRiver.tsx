/**
 * PROTOTYPE — throwaway. Variant B: "Lanes & River".
 *
 * My Books splits into three lanes by condition, so what is open is at the top
 * rather than sorted into the grid. History becomes a river of reading cards:
 * the duration is the headline of each card, and cards are filed under the year
 * they ended in, with the year's tally above them.
 */
import React from 'react';
import { Link } from 'react-router-dom';
import type { Book, Reading } from '../../types';
import { CategoryBadge, Cover, Lead, Outcome } from './atoms';
import {
    anchorDate,
    categoryOf,
    currentReadings,
    dayMonthYear,
    durationDays,
    durationLabel,
    groupedBy,
    readingCounts,
    readingsLabel,
    yearOf,
} from './labels';

const LANES: { status: string; label: string }[] = [
    { status: 'In Progress', label: 'Reading now' },
    { status: 'Completed', label: 'Finished' },
    { status: 'Abandoned', label: 'Stopped' },
];

interface BookSurfaceProps {
    books: Book[];
    history: Reading[];
}

export const LanesBooks: React.FC<BookSurfaceProps> = ({ books, history }) => {
    const current = currentReadings(history);
    const counts = readingCounts(history);

    return (
        <section className="pt-b-books">
            <Lead>One exhibit per book, shelved by where you stand with it.</Lead>

            {LANES.map((lane) => {
                const shelved = books.filter((book) => book.latest_status === lane.status);
                if (shelved.length === 0) return null;

                return (
                    <section key={lane.status} className="pt-b-lane">
                        <header className="pt-b-lane-head">
                            <h2>{lane.label}</h2>
                            <span className="pt-b-count">{shelved.length}</span>
                        </header>

                        <div className="pt-b-shelf">
                            {shelved.map((book) => {
                                const reading = current.get(book.id);
                                const open = lane.status === 'In Progress';
                                const days = durationDays(reading?.start_date, reading?.end_date);
                                const repeats = readingsLabel(counts.get(book.id) ?? 0);

                                return (
                                    <Link key={book.id} to={`/books/${book.id}`} className="pt-b-book">
                                        <Cover book={book} size="md" />
                                        {/* The book, then where you stand with it. */}
                                        <span className="pt-b-book-title">{book.title}</span>
                                        <span className="pt-b-book-category">{categoryOf(book)}</span>
                                        <span className="pt-b-book-meta">
                                            {open
                                                ? `day ${days ?? 1}`
                                                : `${reading?.status === 'Abandoned' ? 'Stopped' : 'Finished'} ${dayMonthYear(reading?.end_date)}`}
                                        </span>
                                        {repeats && <span className="pt-b-book-repeats">{repeats}</span>}
                                    </Link>
                                );
                            })}
                        </div>
                    </section>
                );
            })}
        </section>
    );
};

interface ReadingSurfaceProps {
    history: Reading[];
    books: Book[];
}

export const RiverReadings: React.FC<ReadingSurfaceProps> = ({ history, books }) => {
    const categories = new Map<number, string>();
    for (const book of books) {
        const category = book.bisac_category_label || book.bisac_category?.split('/')[0]?.trim();
        if (category) categories.set(book.id, category);
    }

    const years = groupedBy(history, (reading) => yearOf(anchorDate(reading)));

    return (
        <section className="pt-b-river-page">
            <Lead>One card per reading — how long it took, and how it ended.</Lead>

            {years.map((year) => {
                const finished = year.items.filter((reading) => reading.status === 'Completed');
                const stopped = year.items.filter((reading) => reading.status === 'Abandoned');
                const open = year.items.filter((reading) => reading.status === 'In Progress');
                const totalDays = finished.reduce(
                    (total, reading) => total + (durationDays(reading.start_date, reading.end_date) ?? 0),
                    0
                );

                // Only what there is to say: a year of open readings has no
                // finished count and no days to add up.
                const summary = [
                    finished.length ? `${finished.length} finished` : null,
                    stopped.length ? `${stopped.length} stopped` : null,
                    open.length ? `${open.length} open` : null,
                    totalDays ? `${durationLabel(totalDays)} between them` : null,
                ]
                    .filter(Boolean)
                    .join(' · ');

                return (
                    <section key={year.key} className="pt-b-year">
                        <header className="pt-b-year-head">
                            <h2>{year.key}</h2>
                            <p>{summary}</p>
                        </header>

                        <div className="pt-b-river">
                            {year.items.map((reading) => {
                                const open = reading.status === 'In Progress';
                                const days = durationDays(reading.start_date, reading.end_date);

                                return (
                                    <article key={reading.id} className={`pt-b-card${open ? ' is-open' : ''}`}>
                                        <header className="pt-b-card-head">
                                            <Cover
                                                book={{
                                                    cover_url: reading.book_cover_url,
                                                    thumbnail_url: reading.book_thumbnail_url,
                                                }}
                                                size="sm"
                                            />
                                            <span className="pt-b-card-book">
                                                <Link
                                                    className="pt-b-card-title"
                                                    to={`/books/${reading.book_id}`}
                                                >
                                                    {reading.book_title_main || reading.book_title || 'Unknown Book'}
                                                </Link>
                                                <span className="pt-b-card-author">
                                                    {reading.book_author || 'Unknown author'}
                                                </span>
                                            </span>
                                            <Outcome status={reading.status} rating={reading.rating} showWord />
                                        </header>

                                        <p className="pt-b-figures">
                                            <span className="pt-b-number">{days ?? '—'}</span>
                                            <span className="pt-b-unit">{open ? 'days so far' : 'days'}</span>
                                        </p>

                                        <footer className="pt-b-card-foot">
                                            <span className="pt-b-card-dates">
                                                {dayMonthYear(reading.start_date)} —{' '}
                                                {reading.end_date ? dayMonthYear(reading.end_date) : 'now'}
                                            </span>
                                            <CategoryBadge category={categories.get(reading.book_id)} />
                                        </footer>

                                        {reading.notes && <p className="pt-b-card-notes">{reading.notes}</p>}
                                    </article>
                                );
                            })}
                        </div>
                    </section>
                );
            })}
        </section>
    );
};
