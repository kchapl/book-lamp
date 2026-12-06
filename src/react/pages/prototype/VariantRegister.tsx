/**
 * PROTOTYPE — throwaway. Readings variant D: "Register".
 *
 * A card per Reading that is almost a table row: still a surface with its own
 * hairline and padding, but one per line, so a year of reading fits on a screen.
 * The date leads, the verdict sits in a fixed column, and the duration and
 * category are badges at the end — the same facts as every other card, at the
 * highest density on offer.
 */
import React from 'react';
import { Link } from 'react-router-dom';
import { CategoryBadge, DurationBadge, Lead, Outcome } from './atoms';
import { anchorDate, categoriesByBook, dayMonthYear, groupedBy, yearOf } from './labels';
import type { ReadingSurfaceProps } from './types';

export const RegisterReadings: React.FC<ReadingSurfaceProps> = ({ history, books }) => {
    const categories = categoriesByBook(books);
    const years = groupedBy(history, (reading) => yearOf(anchorDate(reading)));

    return (
        <section className="pt-d-register">
            <Lead>One card per reading, filed by year — dense enough to scroll a decade.</Lead>

            {years.map((year) => (
                <section key={year.key} className="pt-d-year">
                    <h2 className="pt-d-year-head">
                        {year.key}
                        <span className="pt-d-year-count">{year.items.length}</span>
                    </h2>

                    <ol className="pt-d-rows">
                        {year.items.map((reading) => (
                            <li key={reading.id} className="pt-d-card">
                                <span className="pt-d-date">{dayMonthYear(anchorDate(reading))}</span>

                                <span className="pt-d-book">
                                    <Link className="pt-d-title" to={`/books/${reading.book_id}`}>
                                        {reading.book_title_main || reading.book_title || 'Unknown Book'}
                                    </Link>
                                    <span className="pt-d-author">
                                        {reading.book_author || 'Unknown author'}
                                    </span>
                                </span>

                                <span className="pt-d-outcome">
                                    <Outcome status={reading.status} rating={reading.rating} showWord />
                                </span>

                                <DurationBadge
                                    start={reading.start_date}
                                    end={reading.end_date}
                                    open={reading.status === 'In Progress'}
                                />

                                <CategoryBadge category={categories.get(reading.book_id)} />
                            </li>
                        ))}
                    </ol>
                </section>
            ))}
        </section>
    );
};
