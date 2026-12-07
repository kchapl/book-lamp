export interface BookSubject {
    /** The normalised full value, such as "FICTION / Fantasy". */
    category: string;
    /** The major label the subject is counted under. */
    main: string;
    sub?: string | null;
    /** The display label the category filter and the page use. */
    label?: string;
}

export interface Book {
    id: number;
    title: string;
    /** The half that qualifies the edition, stored apart from the title. */
    subtitle?: string;
    author?: string;
    authors?: string[];
    isbn13?: string;
    publication_year?: number;
    thumbnail_url?: string;
    cover_url?: string;
    publisher?: string;
    description?: string;
    series?: string;
    bisac_category?: string;
    /** The binding the reader recorded or a provider supplied. */
    physical_format?: string;
    /** The binding that stored value names, or null when it names none. */
    physical_format_label?: string | null;
    /** The major category label the collection filters by. */
    bisac_category_label?: string;
    /** Every subject the Book carries; a Book may carry several. */
    subjects?: BookSubject[];
    /** The URL segment of the publisher's page, normalised by the API. */
    publisher_slug?: string;
    latest_status?: string;
    /**
     * The Reading that currently represents the Book (see CONTEXT.md), with the
     * fields a card reads. The list endpoint sends it so a card can name the
     * outcome without fetching the whole Reading Log; a Book with no Reading
     * carries null.
     */
    current_reading?: CurrentReading | null;
    /** How many Readings the Book has gathered. */
    reading_count?: number;
    is_owned?: boolean;
    in_reading_list?: boolean;
    readings?: Reading[];
    is_planned?: boolean;
}

/**
 * A Book the reader does not have yet, suggested from what they liked.
 *
 * It is not a Book: it has no readings, no page and usually no id in the
 * collection, which is why it carries the reason it was suggested.
 */
export interface Recommendation {
    id: number;
    title: string;
    author: string;
    isbn13: string;
    justification: string;
    /** The Book in the collection with this ISBN, when the reader already has it. */
    book_id?: number | null;
}

/** Why the recommendation list is empty, as the route reports it. */
export type RecommendationState = 'ok' | 'not_configured' | 'no_liked_books' | 'failed';

export interface Reading {
    id: number;
    book_id: number;
    /** The whole title, as the Reading Log and the MCP tools name the Book. */
    book_title?: string;
    /** The stored main title and subtitle, for a Book exhibit. */
    book_title_main?: string;
    book_subtitle?: string;
    book_author?: string;
    book_authors?: string[];
    book_thumbnail_url?: string;
    book_cover_url?: string;
    book_publication_year?: number;
    latest_status?: string;
    status: string;
    rating?: number;
    start_date?: string;
    end_date?: string;
    notes?: string;
    created_at?: string;
}

/** The fields of a Book's Current Reading that a card draws. */
export type CurrentReading = Pick<
    Reading,
    'id' | 'status' | 'rating' | 'start_date' | 'end_date'
>;

export interface ReadingListItem {
    id: number;
    title: string;
    subtitle?: string;
    author: string;
    thumbnail_url?: string;
    sort_order?: number;
    /** True when the Book already has an open Reading, so it cannot be started. */
    has_open_reading?: boolean;
}

export interface Stats {
    total_books: number;
    total_authors: number;
    total_records: number;
    avg_rating: number;
    status_counts: Record<string, number>;
    rating_distribution: [number, number][];
    top_authors: { name: string; count: number }[];
    top_publishers: { name: string; count: number }[];
    category_distribution: { label: string; count: number }[];
    max_category_count: number;
    yearly_counts: [string, number][];
    max_year_count: number;
    monthly_counts: { index: number; name: string; count: number }[];
    max_month_count: number;
    // New fields
    total_pages_read?: number;
    avg_pages_per_book?: number;
    avg_reading_time_days?: number;
    total_reading_days?: number;
    current_streak?: number;
    longest_streak?: number;
    yearly_goal?: number | null;
    books_this_year?: number;
    goal_progress_percent?: number;
    format_distribution?: { label: string; count: number }[];
    language_distribution?: { label: string; count: number }[];
    top_series?: { name: string; count: number; books: string[] }[];
    category_details?: {
        label: string;
        count: number;
        subcategories: { name: string; count: number }[];
    }[];
    year_comparison?: {
        current_year: number;
        previous_year: number;
        percentage_change: number;
    };
    reading_pace_monthly?: number;
    reading_pace_annualised?: number;
    /** ISO date of the most recent reading, or null when there are none. */
    last_record_date?: string | null;
}

export interface HistoryFilters {
    status: string;
    /**
     * Minimum rating. Named `min_rating` to match the Reading Log's query
     * parameter: it is a floor, where the log page's `rating` is an exact
     * match, and one name for both would hide that.
     */
    min_rating: number;
    year: string;
    sort: string;
}

export interface BooksFilters {
    status: string;
    year: string;
    month: string;
    rating: string;
    category: string;
    /** One of the server's sorts; mirrored back in `sort_options`. */
    sort: string;
}

export interface Job {
    id: string;
    status: 'pending' | 'started' | 'completed' | 'failed';
    progress?: number;
    message?: string;
    result?: string;
    error?: string;
}

/**
 * A book the author page found outside your books.
 *
 * It is Book-shaped because it carries the metadata needed to become one, but
 * it is not one of your Books yet, so it has no id.
 */
export interface ExternalBook extends Omit<Book, 'id'> {
    id?: number | null;
}

/**
 * A candidate from a title-and-author search.
 *
 * It is Book-shaped because it carries what is needed to become one, but its
 * ISBN is what matters: that is the field the reader is missing.
 */
export interface BookMatch extends Partial<Book> {
    isbn13?: string;
}

export interface AuthorPage {
    author_name: string;
    read_books: Book[];
    reading_list_books: Book[];
    unread_books: ExternalBook[];
}

export interface PublisherPage {
    publisher_name: string;
    books: Book[];
}

export interface SeriesPage {
    series_name: string;
    books: Book[];
}

export interface User {
    id: string;
    name: string;
    email?: string;
}

export type Theme = 'light' | 'dark' | 'system';

/**
 * What the sync probe found.
 *
 * `unauthenticated` is not a storage failure: it means the request carried no
 * session, so there is nothing to probe.
 */
export interface SyncDiagnostics {
    status: 'ok' | 'error' | 'unauthenticated';
    storage: 'postgres' | 'memory' | 'unauthenticated';
}

export interface AppInfo {
    /** Short commit the server is running, or the configured version. */
    version: string;
}

export interface AuthStatus {
    is_authenticated: boolean;
    user?: {
        id: number;
        email: string;
        name?: string;
    };
    google_client_id?: string;
}