import React from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { getHistory } from '../services/api';
import { Button, Select, SelectOption } from '../ui';
import { useResource } from '../hooks/useResource';
import { useUrlFilters } from '../hooks/useUrlFilters';
import { DurationBadge, Outcome } from '../components/ReadingOutcome';
import { anchorDate, dayMonthYear, groupedBy, monthYear } from '../utils/readings';
import { IN_PROGRESS_STATUS } from '../utils/status';
import type { HistoryFilters } from '../types';

/** The Reading History's filters, as they appear in the URL. */
const FILTER_KEYS = ['status', 'min_rating', 'year', 'sort'] as const;

/**
 * Readings — the Reading History as a ledger.
 *
 * One line per Reading, filed under the month it happened in, the dates in the
 * lead and no covers: a Reading is what happened and how it ended, so the line
 * carries the Book's title and author, the outcome and how long it took. A Book
 * with several attempts has several lines here — that is the point of the
 * surface, and My Books is where the Book is one card.
 */
const HistoryPage: React.FC = () => {
    const [searchParams] = useSearchParams();
    const { values, set: setUrlFilters, clear } = useUrlFilters(FILTER_KEYS);

    // The URL holds strings; the history's rating floor is a number on the wire.
    const filters: Partial<HistoryFilters> = {
        status: values.status || undefined,
        min_rating: values.min_rating ? parseInt(values.min_rating) : undefined,
        year: values.year || undefined,
        sort: values.sort || 'date_desc',
    };

    const loadHistory = async () => {
        const data = await getHistory(filters);
        return { history: data.history || [], statuses: data.statuses || [] };
    };

    const { data, loading, error } = useResource(loadHistory, [searchParams], {
        errorMessage: 'Failed to load history',
    });

    const history = data?.history ?? [];
    const statuses = data?.statuses ?? [];
    const hasActiveFilters = values.status || values.min_rating || values.year;
    const sort = values.sort || 'date_desc';

    // Month headings only mean something while the history is in date order: the
    // other sorts would start a new heading each time a month came round again.
    const months = sort.startsWith('date')
        ? groupedBy(history, (reading) => monthYear(anchorDate(reading)))
        : [{ key: '', items: history }];

    return (
        <div className="history-page">
            <h1>Readings</h1>

            <div className="history-controls">
                <div className="filter-controls">
                    <Select
                        id="history-status"
                        label="Status"
                        value={values.status}
                        onValueChange={(value) => setUrlFilters({ status: value })}
                    >
                        <SelectOption value="">All Statuses</SelectOption>
                        {statuses.map((status) => (
                            <SelectOption key={status} value={status}>{status}</SelectOption>
                        ))}
                    </Select>

                    <Select
                        id="history-rating"
                        label="Rating"
                        value={values.min_rating}
                        onValueChange={(value) => setUrlFilters({ min_rating: value })}
                    >
                        <SelectOption value="">All Ratings</SelectOption>
                        <SelectOption value="5">5 Stars</SelectOption>
                        <SelectOption value="4">4+ Stars</SelectOption>
                        <SelectOption value="3">3+ Stars</SelectOption>
                        <SelectOption value="2">2+ Stars</SelectOption>
                        <SelectOption value="1">1+ Stars</SelectOption>
                    </Select>

                    <Select
                        id="history-sort"
                        label="Sort"
                        value={sort}
                        onValueChange={(value) => setUrlFilters({ sort: value })}
                    >
                        <SelectOption value="date_desc">Newest First</SelectOption>
                        <SelectOption value="date_asc">Oldest First</SelectOption>
                        <SelectOption value="rating_desc">Highest Rated</SelectOption>
                        <SelectOption value="title">Title</SelectOption>
                    </Select>

                    {hasActiveFilters && (
                        <Button variant="text" onClick={clear}>
                            Clear Filters
                        </Button>
                    )}
                </div>
            </div>

            {loading ? (
                <div className="loading">Loading…</div>
            ) : history.length === 0 ? (
                <div className="empty-state">
                    <h2>No readings yet</h2>
                    <p>Every reading you start, finish or stop is listed here.</p>
                    <Button variant="filled" to="/books">Browse Books</Button>
                </div>
            ) : (
                <div className="ledger">
                    {months.map((month) => (
                        <section key={month.key || 'sorted'} className="ledger-month">
                            {month.key && <h2 className="ledger-heading">{month.key}</h2>}

                            <ol className="ledger-rows">
                                {month.items.map((reading) => {
                                    const open = reading.status === IN_PROGRESS_STATUS;

                                    return (
                                        <li key={reading.id} className="ledger-row">
                                            <span className="ledger-date">
                                                {dayMonthYear(anchorDate(reading))}
                                            </span>

                                            <span className="ledger-body">
                                                <Link
                                                    className="ledger-title"
                                                    to={`/books/${reading.book_id}`}
                                                >
                                                    {reading.book_title_main ||
                                                        reading.book_title ||
                                                        'Unknown Book'}
                                                </Link>
                                                <span className="ledger-meta">
                                                    <span>{reading.book_author || 'Unknown author'}</span>
                                                    {/* The date rail already gives the end, so the line
                                                        only says where the Reading began. */}
                                                    {!open && reading.start_date && (
                                                        <span className="ledger-span">
                                                            · started {dayMonthYear(reading.start_date)}
                                                        </span>
                                                    )}
                                                </span>
                                                {reading.notes && (
                                                    <span className="ledger-notes">{reading.notes}</span>
                                                )}
                                            </span>

                                            <span className="ledger-verdict">
                                                <Outcome status={reading.status} rating={reading.rating} />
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
                </div>
            )}

            {error && <p className="error-message">{error}</p>}
        </div>
    );
};

export default HistoryPage;
