import type { Book, BookMatch, ReadingListItem, Stats, Job, AuthorPage, PublisherPage, SeriesPage, HistoryFilters, BooksFilters, Reading, AuthStatus, SyncDiagnostics, AppInfo, Recommendation, RecommendationState } from '../types';

const API_BASE = '/api';
const UNAUTHORISED_PATH = '/unauthorised';

function getCsrfToken(): string | null {
    const metaTag = document.querySelector('meta[name="csrf-token"]') as HTMLMetaElement | null;
    if (metaTag?.content) {
        return metaTag.content;
    }
    const match = document.cookie.match(/(?:^|;)\s*csrf_token=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : null;
}

async function ensureCsrfToken(): Promise<string | null> {
    let token = getCsrfToken();
    if (!token) {
        try {
            const res = await fetch(`${API_BASE}/csrf-token`, { credentials: 'same-origin' });
            if (res.ok) {
                const data = await res.json();
                token = data.csrf_token;
                if (token) {
                    let metaTag = document.querySelector('meta[name="csrf-token"]') as HTMLMetaElement | null;
                    if (!metaTag) {
                        metaTag = document.createElement('meta');
                        metaTag.name = 'csrf-token';
                        document.head.appendChild(metaTag);
                    }
                    metaTag.content = token;
                }
            }
        } catch (e) {
            console.warn('Failed to fetch CSRF token:', e);
        }
    }
    return token;
}

async function fetchJSON<T>(url: string, options?: RequestInit): Promise<T> {
    const method = (options?.method || 'GET').toUpperCase();
    let csrfToken = getCsrfToken();
    if (method !== 'GET' && !csrfToken) {
        csrfToken = await ensureCsrfToken();
    }

    const headers: Record<string, string> = {
        'Content-Type': 'application/json',
        ...(options?.headers as Record<string, string> || {}),
    };

    if (method !== 'GET' && csrfToken) {
        headers['X-CSRF-Token'] = csrfToken;
    }

    const response = await fetch(url, {
        credentials: 'same-origin',
        ...options,
        headers,
    });

    // Capture X-CSRF-Token header from response if present to update cached session token
    const newCsrfToken = response.headers.get('X-CSRF-Token');
    if (newCsrfToken) {
        let metaTag = document.querySelector('meta[name="csrf-token"]') as HTMLMetaElement | null;
        if (!metaTag) {
            metaTag = document.createElement('meta');
            metaTag.name = 'csrf-token';
            document.head.appendChild(metaTag);
        }
        metaTag.content = newCsrfToken;
    }

    if (!response.ok) {
        if (response.status === 401) {
            // Never steer the browser to the page it is already on: /unauthorised
            // would ask the session-bearing endpoints again, get another 401, and
            // reload itself forever.
            if (window.location.pathname !== UNAUTHORISED_PATH) {
                window.location.href = UNAUTHORISED_PATH;
            }
            throw new Error('Unauthorized');
        }
        const errorData = await response.json().catch(() => null);
        const errorMessage = errorData?.error || response.statusText;
        throw new Error(`HTTP ${response.status}: ${errorMessage}`);
    }

    return response.json();
}

// Jobs API
export async function getJobStatus(jobId: string): Promise<Job> {
    return fetchJSON<Job>(`${API_BASE}/jobs/${jobId}`);
}

// Settings API
export async function updateSettings(settings: Record<string, string>): Promise<void> {
    await fetchJSON(`${API_BASE}/settings`, {
        method: 'POST',
        body: JSON.stringify(settings),
    });
}

// Auth API
export async function authenticateWithGoogle(credential: string): Promise<{ ok?: boolean; success?: boolean; error?: string }> {
    return fetchJSON(`${API_BASE}/auth/google`, {
        method: 'POST',
        body: JSON.stringify({ credential }),
    });
}

export async function getAuthStatus(): Promise<AuthStatus> {
    return fetchJSON<AuthStatus>(`${API_BASE}/auth/status`);
}

export async function logout(): Promise<{ ok: boolean }> {
    return fetchJSON<{ ok: boolean }>(`${API_BASE}/auth/logout`, {
        method: 'POST',
    });
}

// Deployment info
export async function getAppInfo(): Promise<AppInfo> {
    return fetchJSON<AppInfo>(`${API_BASE}/app-info`);
}

// Sync diagnostics
export async function getSyncDiagnostics(): Promise<SyncDiagnostics> {
    return fetchJSON<SyncDiagnostics>(`${API_BASE}/sync/diagnostics`);
}

// Recommendations
export async function getRecommendations(): Promise<{
    recommendations: Recommendation[];
    /** Why the list is empty, when it is. */
    state: RecommendationState;
}> {
    return fetchJSON(`${API_BASE}/recommendations`);
}

// Books API
export async function getBooks(filters?: Partial<BooksFilters>): Promise<{
    books: Book[];
    sort: string;
    sort_options: Record<string, string>;
    filters: BooksFilters;
    categories: string[];
}> {
    const params = new URLSearchParams();
    if (filters) {
        Object.entries(filters).forEach(([key, value]) => {
            if (value) params.set(key, value);
        });
    }
    const query = params.toString();
    return fetchJSON(`${API_BASE}/books${query ? `?${query}` : ''}`);
}

export async function getBookDetail(bookId: number): Promise<Book> {
    return fetchJSON<Book>(`${API_BASE}/books/${bookId}`);
}

/**
 * The create-a-book payload. The endpoint reads `isbn`, not the Book's
 * `isbn13`, and uses it to de-duplicate against the Books already logged.
 *
 * Creating a Book also puts it in the reader's reading list: adding it is how
 * they say they mean to read it, so no caller has to ask.
 */
export type NewBook = Partial<Book> & { isbn?: string };

export async function createBook(book: NewBook): Promise<Book> {
    return fetchJSON<Book>(`${API_BASE}/books`, {
        method: 'POST',
        body: JSON.stringify(book),
    });
}

export async function updateBook(bookId: number, book: Partial<Book>): Promise<void> {
    await fetchJSON(`${API_BASE}/books/${bookId}/edit`, {
        method: 'POST',
        body: JSON.stringify(book),
    });
}

export async function deleteBook(bookId: number): Promise<void> {
    await fetchJSON(`${API_BASE}/books/${bookId}/delete`, {
        method: 'POST',
    });
}

export async function searchBooks(query: string): Promise<{
    books: Book[];
    search_query: string;
}> {
    const params = new URLSearchParams({ q: query });
    return fetchJSON(`${API_BASE}/books/search?${params}`);
}

// Readings API
export async function createReading(bookId: number, record: Partial<Reading>): Promise<Reading> {
    return fetchJSON<Reading>(`${API_BASE}/books/${bookId}/readings`, {
        method: 'POST',
        body: JSON.stringify(record),
    });
}

export async function updateReading(recordId: number, record: Partial<Reading>): Promise<void> {
    await fetchJSON(`${API_BASE}/readings/${recordId}/edit`, {
        method: 'POST',
        body: JSON.stringify(record),
    });
}

export async function deleteReading(recordId: number): Promise<void> {
    await fetchJSON(`${API_BASE}/readings/${recordId}/delete`, {
        method: 'POST',
    });
}

// Reading List API
export async function getReadingList(): Promise<{ books: ReadingListItem[] }> {
    return fetchJSON<{ books: ReadingListItem[] }>(`${API_BASE}/reading-list`);
}

export async function reorderReadingList(bookIds: number[]): Promise<void> {
    await fetchJSON(`${API_BASE}/reading-list/reorder`, {
        method: 'POST',
        body: JSON.stringify({ book_ids: bookIds }),
    });
}

export async function removeFromReadingList(bookId: number): Promise<void> {
    await fetchJSON(`${API_BASE}/reading-list/remove/${bookId}`, {
        method: 'POST',
    });
}

export async function startReading(bookId: number): Promise<void> {
    await fetchJSON(`${API_BASE}/books/${bookId}/start-reading`, {
        method: 'POST',
    });
}

export async function addToReadingList(bookId: number): Promise<void> {
    await fetchJSON(`${API_BASE}/books/${bookId}/add-to-reading-list`, {
        method: 'POST',
    });
}

// History API
export async function getHistory(filters?: Partial<HistoryFilters>): Promise<{
    history: Reading[];
    statuses: string[];
    filters: HistoryFilters;
}> {
    const params = new URLSearchParams();
    if (filters) {
        Object.entries(filters).forEach(([key, value]) => {
            if (value !== undefined && value !== '') params.set(key, String(value));
        });
    }
    const query = params.toString();
    return fetchJSON(`${API_BASE}/history${query ? `?${query}` : ''}`);
}

// Dashboard/Stats API
export async function getStats(): Promise<Stats> {
    return fetchJSON<Stats>(`${API_BASE}/dashboard`);
}

// Author/Publisher pages
export async function getAuthorPage(authorSlug: string): Promise<AuthorPage> {
    return fetchJSON<AuthorPage>(`${API_BASE}/author/${authorSlug}`);
}

export async function getPublisherPage(publisherSlug: string): Promise<PublisherPage> {
    return fetchJSON<PublisherPage>(`${API_BASE}/publisher/${publisherSlug}`);
}

export async function getSeriesPage(seriesSlug: string): Promise<SeriesPage> {
    // The segment is a name, not a slug, so it has to be encoded here: a colon
    // or an ampersand would otherwise end or split the path.
    return fetchJSON<SeriesPage>(`${API_BASE}/series/${encodeURIComponent(seriesSlug)}`);
}

// ISBN lookup
export async function lookupISBN(isbn: string): Promise<Book | null> {
    const params = new URLSearchParams({ isbn });
    return fetchJSON(`${API_BASE}/books/lookup?${params}`);
}

// Find a Book the reader does not own yet, by title or author.
export async function discoverBooks(query: string): Promise<BookMatch[]> {
    const params = new URLSearchParams({ q: query });
    const data = await fetchJSON<{ books: BookMatch[] }>(`${API_BASE}/books/discover?${params}`);
    return data.books;
}

// Title and author lookup
export async function findBooksByTitleAuthor(title: string, author: string): Promise<BookMatch[]> {
    const params = new URLSearchParams({ title, author });
    const data = await fetchJSON<{ books: BookMatch[] }>(`${API_BASE}/books/matches?${params}`);
    return data.books;
}

// Fill in covers for Books that have none. No ids means the whole collection.
export async function fetchCovers(bookIds: number[] = []): Promise<{ job_id: string }> {
    return fetchJSON(`${API_BASE}/books/fetch-covers`, {
        method: 'POST',
        body: JSON.stringify({ book_ids: bookIds }),
    });
}