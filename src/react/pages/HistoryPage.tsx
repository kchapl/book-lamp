import React from 'react';
import { useSearchParams } from 'react-router-dom';
import BookExhibit from '../components/BookExhibit';
import { getHistory } from '../services/api';
import { Button, Select, SelectOption } from '../ui';
import { useResource } from '../hooks/useResource';
import { useUrlFilters } from '../hooks/useUrlFilters';
import { formatDate } from '../utils/format';
import { RATED_STATUS, statusClass } from '../utils/status';
import { PrototypeReadings, PrototypeSwitcher, usePrototypeBooks, useReadingVariant } from './prototype';
import type { Book, HistoryFilters, Reading } from '../types';

/** The reading log's filters, as they appear in the URL. */
const FILTER_KEYS = ['status', 'min_rating', 'year', 'sort'] as const;

/** One Book's Readings, as the log groups them for display. */
interface HistoryGroup {
    bookId: number;
    book: Book;
    records: Reading[];
}

const HistoryPage: React.FC = () => {
    const [searchParams] = useSearchParams();
    const { values, set: setUrlFilters, clear } = useUrlFilters(FILTER_KEYS);

    // The URL holds strings; the log's rating floor is a number on the wire.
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

    // PROTOTYPE — `?variant=` swaps the grouped-by-book log for an experimental
    // reading-centric layout. Without it the real page renders, untouched. The
    // collection is fetched only for the categories a Reading does not carry
    // (see ./prototype).
    const variant = useReadingVariant();
    const prototypeBooks = usePrototypeBooks(variant !== null);

    // Group by the Book itself, not by its title. A plain object keyed by title
    // enumerates integer-like keys first — which hoists a Book called "1983" to
    // the top of the log whatever the sort — and folds two Books that share a
    // title into one group. A Map keyed by the Reading's book_id keeps both the
    // order the API returned and the Books apart.
    const groupedHistory = history.reduce((groups, record) => {
        const group = groups.get(record.book_id);
        if (group) {
            group.records.push(record);
        } else {
            groups.set(record.book_id, {
                bookId: record.book_id,
                book: {
                    id: record.book_id,
                    title: record.book_title_main || record.book_title || 'Unknown Book',
                    subtitle: record.book_subtitle,
                    author: record.book_author,
                    authors: record.book_authors,
                    thumbnail_url: record.book_thumbnail_url,
                    cover_url: record.book_cover_url,
                    publication_year: record.book_publication_year,
                    latest_status: record.latest_status,
                },
                records: [record],
            });
        }
        return groups;
    }, new Map<number, HistoryGroup>());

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
                        value={values.sort || 'date_desc'}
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
            ) : variant ? (
                <PrototypeReadings variant={variant} history={history} books={prototypeBooks} />
            ) : (
                <div className="history-list">
                    {[...groupedHistory.values()].map((group) => (
                        <div key={group.bookId} className="history-group">
                            <div className="history-book">
                                <BookExhibit book={group.book} titleAs="h2" showStatus={false} />
                            </div>
                            <div className="records-list">
                                {group.records.map((record) => (
                                    <div key={record.id} className="history-record">
                                        <div className="record-main">
                                            <span className={`status-badge ${statusClass(record.status)}`}>
                                                {record.status}
                                            </span>
                                            {record.status === RATED_STATUS && record.rating ? (
                                                <span className="rating">{'★'.repeat(record.rating)}{'☆'.repeat(5 - record.rating)}</span>
                                            ) : null}
                                            <span className="dates">
                                                {formatDate(record.start_date)} –{' '}
                                                {record.end_date ? formatDate(record.end_date) : 'Present'}
                                            </span>
                                        </div>
                                        {record.notes && (
                                            <p className="notes">{record.notes}</p>
                                        )}
                                    </div>
                                ))}
                            </div>
                        </div>
                    ))}
                </div>
            )}

            {error && <p className="error-message">{error}</p>}

            {variant && <PrototypeSwitcher axis="readings" current={variant} />}
        </div>
    );
};

export default HistoryPage;
