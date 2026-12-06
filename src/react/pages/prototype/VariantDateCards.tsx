/**
 * PROTOTYPE — throwaway. Readings variant E: "Date-led".
 *
 * A card per Reading where the day is the biggest thing on it: the number, then
 * the month and year, with the verdict beside them. No cover, so the log reads as
 * a calendar of reading rather than a shelf of covers. The title and author are
 * what happened that day; the footer keeps the start and the duration.
 */
import React from 'react';
import { Link } from 'react-router-dom';
import { CategoryBadge, Lead, Outcome } from './atoms';
import {
    anchorDate,
    categoriesByBook,
    dayMonthYear,
    durationDays,
    durationLabel,
    groupedBy,
    yearOf,
} from './labels';
import type { ReadingSurfaceProps } from './types';

export const DateCardReadings: React.FC<ReadingSurfaceProps> = ({ history, books }) => {
    const categories = categoriesByBook(books);
    const years = groupedBy(history, (reading) => yearOf(anchorDate(reading)));

    return (
        <section className="pt-e-dates">
            <Lead>One card per reading, led by the day it ended — the log as a calendar.</Lead>

            {years.map((year) => (
                <section key={year.key} className="pt-e-year">
                    <h2 className="pt-e-year-head">
                        {year.key}
                        <span className="pt-e-year-count">{year.items.length}</span>
                    </h2>

                    <div className="pt-e-grid">
                        {year.items.map((reading) => {
                            const [day, ...rest] = dayMonthYear(anchorDate(reading)).split(' ');
                            const days = durationDays(reading.start_date, reading.end_date);
                            const open = reading.status === 'In Progress';

                            return (
                                <article key={reading.id} className={`pt-e-card${open ? ' is-open' : ''}`}>
                                    <header className="pt-e-head">
                                        <span className="pt-e-day">{day}</span>
                                        <span className="pt-e-month">{rest.join(' ')}</span>
                                        <span className="pt-e-outcome">
                                            <Outcome status={reading.status} rating={reading.rating} showWord />
                                        </span>
                                    </header>

                                    <Link className="pt-e-title" to={`/books/${reading.book_id}`}>
                                        {reading.book_title_main || reading.book_title || 'Unknown Book'}
                                    </Link>
                                    <span className="pt-e-author">
                                        {reading.book_author || 'Unknown author'}
                                    </span>

                                    <footer className="pt-e-foot">
                                        <span className="pt-e-span">
                                            started {dayMonthYear(reading.start_date)}
                                            {days !== null && ` · ${durationLabel(days)}`}
                                        </span>
                                        <CategoryBadge category={categories.get(reading.book_id)} />
                                    </footer>
                                </article>
                            );
                        })}
                    </div>
                </section>
            ))}
        </section>
    );
};
