/**
 * PROTOTYPE — throwaway. Readings variant A: "Ledger".
 *
 * The original reading-centric layout, back by request: one line per Reading,
 * filed under the month it happened in, the dates in the lead, no covers. A
 * Reading is what happened and how it ended, so the line carries neither the
 * Book's category nor its cover — just the title, the author, the outcome and
 * how long it took.
 */
import React from 'react';
import { Link } from 'react-router-dom';
import { DurationBadge, Lead, Outcome } from './atoms';
import { anchorDate, dayMonthYear, groupedBy, monthYear } from './labels';
import type { ReadingSurfaceProps } from './types';

export const LedgerReadings: React.FC<ReadingSurfaceProps> = ({ history }) => {
    const months = groupedBy(history, (reading) => monthYear(anchorDate(reading)));

    return (
        <section className="pt-l-ledger">
            <Lead>One line per reading — each start, and how it ended.</Lead>

            {months.map((month) => (
                <section key={month.key} className="pt-l-month">
                    <h2 className="pt-l-heading">{month.key}</h2>

                    <ol className="pt-l-rows">
                        {month.items.map((reading) => {
                            const open = reading.status === 'In Progress';

                            return (
                                <li key={reading.id} className="pt-l-row">
                                    <span className="pt-l-date">{dayMonthYear(anchorDate(reading))}</span>

                                    <span className="pt-l-body">
                                        <Link className="pt-l-title" to={`/books/${reading.book_id}`}>
                                            {reading.book_title_main || reading.book_title || 'Unknown Book'}
                                        </Link>
                                        <span className="pt-l-meta">
                                            <span>{reading.book_author || 'Unknown author'}</span>
                                            {/* The date rail already gives the end, so the
                                                line only says where the Reading began. */}
                                            {!open && (
                                                <span className="pt-l-span">
                                                    · started {dayMonthYear(reading.start_date)}
                                                </span>
                                            )}
                                        </span>
                                    </span>

                                    <span className="pt-l-verdict">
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
