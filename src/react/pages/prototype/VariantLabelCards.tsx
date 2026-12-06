/**
 * PROTOTYPE — throwaway. Readings variant F: "Label card".
 *
 * A card per Reading shaped like the wall label it imitates: the cover band on
 * the left, then a label whose first line is the title, whose second is the
 * author, and whose facts are set small-caps underneath — what happened, how long
 * it took, what it was. Stars sit on the label's own top-right corner.
 */
import React from 'react';
import { Link } from 'react-router-dom';
import { CategoryBadge, Cover, Lead, Outcome } from './atoms';
import {
    anchorDate,
    categoriesByBook,
    dayMonthYear,
    durationDays,
    durationLabel,
    groupedBy,
    outcomeWord,
    yearOf,
} from './labels';
import type { ReadingSurfaceProps } from './types';

export const LabelCardReadings: React.FC<ReadingSurfaceProps> = ({ history, books }) => {
    const categories = categoriesByBook(books);
    const years = groupedBy(history, (reading) => yearOf(anchorDate(reading)));

    return (
        <section className="pt-f-labels">
            <Lead>One card per reading, mounted as a wall label: cover, title, then the facts.</Lead>

            {years.map((year) => (
                <section key={year.key} className="pt-f-year">
                    <h2 className="pt-f-year-head">{year.key}</h2>

                    <div className="pt-f-grid">
                        {year.items.map((reading) => {
                            const days = durationDays(reading.start_date, reading.end_date);
                            const open = reading.status === 'In Progress';

                            return (
                                <article key={reading.id} className="pt-f-card">
                                    <Cover
                                        book={{
                                            cover_url: reading.book_cover_url,
                                            thumbnail_url: reading.book_thumbnail_url,
                                        }}
                                        size="md"
                                    />

                                    <div className="pt-f-label">
                                        <div className="pt-f-label-head">
                                            <Link className="pt-f-title" to={`/books/${reading.book_id}`}>
                                                {reading.book_title_main || reading.book_title || 'Unknown Book'}
                                            </Link>
                                            <Outcome
                                                status={reading.status}
                                                rating={reading.rating}
                                                showWord
                                            />
                                        </div>

                                        <span className="pt-f-author">
                                            {reading.book_author || 'Unknown author'}
                                        </span>

                                        <p className="pt-f-facts">
                                            {/* The chip already says Reading while one is open. */}
                                            {!open && (
                                                <span className="pt-f-fact">
                                                    <span className="pt-f-key">{outcomeWord(reading.status)}</span>{' '}
                                                    {dayMonthYear(anchorDate(reading))}
                                                </span>
                                            )}
                                            {days !== null && (
                                                <span className="pt-f-fact">
                                                    <span className="pt-f-key">{open ? 'So far' : 'Took'}</span>{' '}
                                                    {durationLabel(days)}
                                                </span>
                                            )}
                                            <span className="pt-f-fact">
                                                <span className="pt-f-key">Started</span>{' '}
                                                {dayMonthYear(reading.start_date)}
                                            </span>
                                        </p>

                                        <CategoryBadge category={categories.get(reading.book_id)} />
                                    </div>
                                </article>
                            );
                        })}
                    </div>
                </section>
            ))}
        </section>
    );
};
