/**
 * BookDetailPage's Reading history: the "Add reading" form, and the per-row
 * edit and delete controls.
 *
 * The API requires a start date, and a Reading that has ended must also carry an
 * end date (see book_lamp/utils/readings.py). The form used to send neither, so
 * every submission came back 400 and the failure was swallowed into
 * console.error. These tests therefore assert on both halves: the payload the
 * form sends, and that a rejection actually reaches the reader.
 *
 * A Book whose Reading was In Progress had no way to record that it had
 * finished: the history rows were read-only, so the status could not be
 * corrected from the Book page. The rows now carry edit and delete controls,
 * wired to the routes the API client already wrapped.
 *
 * Like AddBookPage, this page drives Material Web controls, so fields are
 * addressed by the id the page gives the host element and buttons by their
 * slotted label. Two dialogs share a "Delete" label, so the reading dialog's
 * actions are addressed within that dialog.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import BookDetailPage from '../BookDetailPage';
import {
    addToReadingList,
    createReading,
    deleteReading,
    getBookDetail,
    removeFromReadingList,
    startReading,
    updateBook,
    updateReading,
} from '../../services/api';
import {
    CollectionRevisionProvider,
    useRefreshCollection,
} from '../../hooks/useCollectionRevision';

vi.mock('../../services/api', () => ({
    getBookDetail: vi.fn(),
    updateBook: vi.fn(),
    createReading: vi.fn(),
    updateReading: vi.fn(),
    deleteReading: vi.fn(),
    addToReadingList: vi.fn(),
    removeFromReadingList: vi.fn(),
    startReading: vi.fn(),
}));

const detail = vi.mocked(getBookDetail);
const save = vi.mocked(updateBook);
const create = vi.mocked(createReading);
const update = vi.mocked(updateReading);
const remove = vi.mocked(deleteReading);
const start = vi.mocked(startReading);
const removeFromList = vi.mocked(removeFromReadingList);
const addToList = vi.mocked(addToReadingList);

const BUTTON_SELECTOR =
    'md-filled-button, md-filled-tonal-button, md-outlined-button, md-text-button';

const renderPage = () =>
    render(
        <MemoryRouter initialEntries={['/books/1']}>
            <Routes>
                <Route path="/books/:bookId" element={<BookDetailPage />} />
            </Routes>
        </MemoryRouter>
    );

/** A Material Web control host, addressed by the id the page gives it. */
const field = (id: string) => document.getElementById(id) as (HTMLElement & { value: string }) | null;

/** The Material Web button whose visible label matches. */
const button = (name: RegExp) => screen.getByText(name).closest(BUTTON_SELECTOR) as HTMLElement;

/** A button inside the dialog carrying this headline. */
const dialogButton = (headline: string, name: RegExp) => {
    const dialog = screen.getByText(headline).closest('md-dialog') as HTMLElement;
    return within(dialog).getByText(name).closest(BUTTON_SELECTOR) as HTMLElement;
};

/** A button inside the row's edit form, which the page labels "Edit reading". */
const editFormButton = (name: RegExp) => {
    const form = screen.getByText(/edit reading/i).closest('.reading-form') as HTMLElement;
    return within(form).getByText(name).closest(BUTTON_SELECTOR) as HTMLElement;
};

/** Type into a Material Web field: set the host value, then report the input. */
function typeInto(id: string, value: string) {
    const input = field(id);
    if (!input) throw new Error(`No field #${id}`);
    input.value = value;
    fireEvent.input(input);
}

/*
 * There is deliberately no test here for an open Reading (In Progress) sending
 * no end date. Material Web's select keeps its value in a shadow-root menu that
 * jsdom cannot drive: setting `.value` on the host does not stick and no
 * `change` payload arrives, so the form can only be exercised in the status it
 * starts in. That branch is covered by `src/react/utils/__tests__/reading.test.ts`
 * against the same `readingPayload` this page calls.
 */

async function openAddReading() {
    await waitFor(() => expect(screen.getByText(/add reading/i)).toBeInTheDocument());
    fireEvent.click(button(/add reading/i));
    await waitFor(() => expect(field('record-start-date')).toBeInTheDocument());
}

/** The Book whose Reading is still open, which the issue is about. */
const openReading = {
    id: 11,
    book_id: 1,
    status: 'In Progress',
    start_date: '2026-10-01',
    rating: 0,
};

/** A Reading that has ended, so its form carries an end-date control. */
const completedReading = {
    id: 12,
    book_id: 1,
    status: 'Completed',
    start_date: '2026-10-01',
    end_date: '2026-10-11',
    rating: 5,
};

/** Open the row's edit form and wait for it to be filled in from the Reading. */
async function openEditReading() {
    await waitFor(() => expect(screen.getByLabelText(/edit reading of 2026-10-01/i)).toBeInTheDocument());
    fireEvent.click(screen.getByLabelText(/edit reading of 2026-10-01/i));
    await waitFor(() => expect(field('edit-record-start-date')).toBeInTheDocument());
}

beforeEach(() => {
    vi.clearAllMocks();
    detail.mockResolvedValue({ id: 1, title: 'Project Hail Mary', author: 'Andy Weir', readings: [] });
    create.mockResolvedValue({ id: 1, book_id: 1, status: 'Completed' });
});

describe('BookDetailPage background refresh', () => {
    const RefreshButton: React.FC = () => {
        const refreshCollection = useRefreshCollection();
        return <button onClick={refreshCollection}>Refresh collection</button>;
    };

    it('refetches the Book when a background run changes the collection', async () => {
        render(
            <MemoryRouter initialEntries={['/books/1']}>
                <CollectionRevisionProvider>
                    <Routes>
                        <Route path="/books/:bookId" element={<BookDetailPage />} />
                    </Routes>
                    <RefreshButton />
                </CollectionRevisionProvider>
            </MemoryRouter>
        );

        await waitFor(() => expect(detail).toHaveBeenCalledTimes(1));

        fireEvent.click(screen.getByText('Refresh collection'));

        await waitFor(() => expect(detail).toHaveBeenCalledTimes(2));
    });
});

describe('BookDetailPage add reading', () => {
    it('sends a start date and an end date for a Reading that has ended', async () => {
        renderPage();
        await openAddReading();

        typeInto('record-start-date', '2026-10-01');
        typeInto('record-end-date', '2026-10-11');
        fireEvent.click(button(/^add$/i));

        await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
        expect(create).toHaveBeenCalledWith(1, {
            status: 'Completed',
            start_date: '2026-10-01',
            end_date: '2026-10-11',
            rating: 5,
        });
    });

    it("links the Book's series to that series' page", async () => {
        detail.mockResolvedValue({
            id: 1,
            isbn13: '9780306406157',
            title: 'The Final Empire',
            author: 'Brandon Sanderson',
            series: 'Mistborn: Era 1',
            readings: [],
        });

        renderPage();

        const link = await screen.findByRole('link', { name: 'Mistborn: Era 1' });
        expect(link).toHaveAttribute('href', '/series/Mistborn%3A%20Era%201');
    });

    it('shows why the API refused a Reading instead of swallowing it', async () => {
        create.mockRejectedValue(new Error('HTTP 400: an end date is required when a Reading is Completed'));

        renderPage();
        await openAddReading();

        typeInto('record-start-date', '2026-10-01');
        fireEvent.click(button(/^add$/i));

        await waitFor(() => expect(screen.getByText(/end date is required/i)).toBeInTheDocument());
    });
});

describe('BookDetailPage placard links', () => {
    const linkedBook = {
        id: 1,
        isbn13: '9780306406157',
        title: 'The Left Hand of Darkness',
        author: 'Ursula K. Le Guin',
        authors: ['Ursula K. Le Guin'],
        isbn13: '9780441478125',
        publication_year: 1969,
        publisher: 'Harper & Row',
        publisher_slug: 'harper-&-row',
        bisac_category: 'Fiction / Science Fiction',
        bisac_category_label: 'Fiction',
        series: 'Hainish Cycle',
        readings: [],
    };

    it('links the author, publisher and subject to their pages', async () => {
        detail.mockResolvedValue(linkedBook);

        renderPage();

        expect(await screen.findByRole('link', { name: 'Ursula K. Le Guin' })).toHaveAttribute(
            'href',
            '/author/ursula-k-le-guin'
        );
        expect(screen.getByRole('link', { name: 'Harper & Row' })).toHaveAttribute(
            'href',
            '/publisher/harper-%26-row'
        );
        // The link carries the label the collection filters by, not the raw
        // subject string, so arriving there selects the filter.
        expect(screen.getByRole('link', { name: 'Fiction' })).toHaveAttribute(
            'href',
            '/books?category=Fiction'
        );
        expect(screen.getByRole('link', { name: 'Hainish Cycle' })).toHaveAttribute(
            'href',
            '/series/Hainish%20Cycle'
        );
    });

    it('leaves the year and the ISBN as plain text', async () => {
        detail.mockResolvedValue(linkedBook);

        renderPage();

        await screen.findByText('The Left Hand of Darkness');
        expect(screen.queryByRole('link', { name: '1969' })).not.toBeInTheDocument();
        expect(screen.queryByRole('link', { name: '9780441478125' })).not.toBeInTheDocument();
    });

    it('renders no empty links for the values the Book lacks', async () => {
        detail.mockResolvedValue({ id: 1, title: 'A Book with No Metadata', readings: [] });

        renderPage();

        await screen.findByText('A Book with No Metadata');
        expect(screen.queryByRole('link')).not.toBeInTheDocument();
    });

    it('links each author of a co-authored Book separately', async () => {
        detail.mockResolvedValue({
            id: 1,
            isbn13: '9780306406157',
            title: 'Good Omens',
            author: 'Neil Gaiman, Terry Pratchett',
            authors: ['Neil Gaiman', 'Terry Pratchett'],
            readings: [],
        });

        renderPage();

        expect(await screen.findByRole('link', { name: 'Neil Gaiman' })).toHaveAttribute(
            'href',
            '/author/neil-gaiman'
        );
        expect(screen.getByRole('link', { name: 'Terry Pratchett' })).toHaveAttribute(
            'href',
            '/author/terry-pratchett'
        );
    });
});

describe('BookDetailPage edit book', () => {
    /** A Book two people wrote: its Authors are a list, not a joined string. */
    const coauthored = {
        id: 1,
        isbn13: '9780306406157',
        title: 'Good Omens',
        author: 'Neil Gaiman, Terry Pratchett',
        authors: ['Neil Gaiman', 'Terry Pratchett'],
        readings: [],
    };

    async function openEditBook() {
        await waitFor(() => expect(button(/^edit$/i)).toBeInTheDocument());
        fireEvent.click(button(/^edit$/i));
        await waitFor(() => expect(field('edit-author-0')).toBeInTheDocument());
    }

    /** The Authors the last save sent, which is what the endpoint stores. */
    function savedAuthors(): unknown {
        return (save.mock.calls[0][1] as Record<string, unknown>).authors;
    }

    it('opens one Author row per author, in the order the Book credits them', async () => {
        detail.mockResolvedValue(coauthored);

        renderPage();
        await openEditBook();

        expect(field('edit-author-0')?.value).toBe('Neil Gaiman');
        expect(field('edit-author-1')?.value).toBe('Terry Pratchett');
    });

    it('shows the stored subtitle under the heading and lets an edit correct it', async () => {
        const withSubtitle = {
            ...coauthored,
            title: 'The Spy and the Traitor',
            subtitle: 'The Greatest Espionage Story of the Cold War',
        };
        detail.mockResolvedValue(withSubtitle);
        save.mockResolvedValue(undefined);

        renderPage();

        const heading = await screen.findByRole('heading', {
            level: 1,
            name: 'The Spy and the Traitor',
        });
        expect(heading.textContent).toBe('The Spy and the Traitor');
        expect(screen.getByText('The Greatest Espionage Story of the Cold War')).toHaveClass(
            'book-subtitle-heading'
        );

        fireEvent.click(button(/^edit$/i));
        await waitFor(() => expect(field('edit-subtitle')).toBeInTheDocument());
        expect(field('edit-subtitle')?.value).toBe(
            'The Greatest Espionage Story of the Cold War'
        );

        typeInto('edit-subtitle', 'A True Story');
        fireEvent.click(button(/^save$/i));

        await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
        expect(save).toHaveBeenCalledWith(
            1,
            expect.objectContaining({
                title: 'The Spy and the Traitor',
                subtitle: 'A True Story',
            })
        );
    });

    it('sends the names as a list when an unrelated field is saved', async () => {
        detail.mockResolvedValue(coauthored);
        save.mockResolvedValue(undefined);

        renderPage();
        await openEditBook();

        typeInto('edit-title', 'Good Omens (1990)');
        fireEvent.click(button(/^save$/i));

        await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
        expect(save).toHaveBeenCalledWith(
            1,
            expect.objectContaining({ title: 'Good Omens (1990)' })
        );
        expect(savedAuthors()).toEqual(['Neil Gaiman', 'Terry Pratchett']);
        // The joined display string is output only: never sent as input.
        expect(save.mock.calls[0][1]).not.toHaveProperty('author');
    });

    it('replaces only the author whose row was edited', async () => {
        detail.mockResolvedValue(coauthored);
        save.mockResolvedValue(undefined);

        renderPage();
        await openEditBook();

        typeInto('edit-author-1', 'Sir Terry Pratchett');
        fireEvent.click(button(/^save$/i));

        await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
        expect(savedAuthors()).toEqual(['Neil Gaiman', 'Sir Terry Pratchett']);
    });

    it('adds an author in the row that was added', async () => {
        detail.mockResolvedValue({
            id: 1,
            isbn13: '9780306406157',
            title: 'Good Omens',
            author: 'Neil Gaiman',
            authors: ['Neil Gaiman'],
            readings: [],
        });
        save.mockResolvedValue(undefined);

        renderPage();
        await openEditBook();

        fireEvent.click(button(/add author/i));
        await waitFor(() => expect(field('edit-author-1')).toBeInTheDocument());
        typeInto('edit-author-1', 'Terry Pratchett');
        fireEvent.click(button(/^save$/i));

        await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
        expect(savedAuthors()).toEqual(['Neil Gaiman', 'Terry Pratchett']);
    });

    it('drops the author whose row was removed, keeping the rest in order', async () => {
        detail.mockResolvedValue({
            id: 1,
            isbn13: '9780306406157',
            title: 'Three Authors',
            author: 'Ann One, Bob Two, Cat Three',
            authors: ['Ann One', 'Bob Two', 'Cat Three'],
            readings: [],
        });
        save.mockResolvedValue(undefined);

        renderPage();
        await openEditBook();

        fireEvent.click(screen.getByLabelText(/remove author 2/i));
        fireEvent.click(button(/^save$/i));

        await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
        expect(savedAuthors()).toEqual(['Ann One', 'Cat Three']);
    });

    it('leaves a whitespace-only row out of the list it saves', async () => {
        detail.mockResolvedValue(coauthored);
        save.mockResolvedValue(undefined);

        renderPage();
        await openEditBook();

        typeInto('edit-author-1', '   ');
        fireEvent.click(button(/^save$/i));

        await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
        expect(savedAuthors()).toEqual(['Neil Gaiman']);
    });

    it('refuses to save when every author row is empty, and says why', async () => {
        detail.mockResolvedValue(coauthored);

        renderPage();
        await openEditBook();

        typeInto('edit-author-0', ' ');
        typeInto('edit-author-1', '');
        fireEvent.click(button(/^save$/i));

        expect(await screen.findByText(/an author is required/i)).toBeInTheDocument();
        expect(save).not.toHaveBeenCalled();
        // The form stays open so the reader can fill a row in.
        expect(field('edit-author-0')).toBeInTheDocument();
    });

    it('refuses to save a Book whose ISBN has been cleared, and says why', async () => {
        detail.mockResolvedValue({
            id: 1,
            title: 'Piranesi',
            authors: ['Susanna Clarke'],
            isbn13: '9781635575637',
            readings: [],
        });

        renderPage();
        await openEditBook();

        typeInto('edit-isbn', '');
        fireEvent.click(button(/^save$/i));

        expect(await screen.findByText(/an isbn is required/i)).toBeInTheDocument();
        expect(save).not.toHaveBeenCalled();
    });

    it('opens a Book that carries only the display string with one row', async () => {
        detail.mockResolvedValue({
            id: 1,
            isbn13: '9780306406157',
            title: 'Piranesi',
            author: 'Susanna Clarke',
            readings: [],
        });
        save.mockResolvedValue(undefined);

        renderPage();
        await openEditBook();

        expect(field('edit-author-0')?.value).toBe('Susanna Clarke');

        fireEvent.click(button(/^save$/i));

        await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
        expect(savedAuthors()).toEqual(['Susanna Clarke']);
    });
});

describe('BookDetailPage edit reading', () => {
    it('offers an edit control on a Reading in the history', async () => {
        detail.mockResolvedValue({ id: 1, title: 'Project Hail Mary', readings: [openReading] });

        renderPage();

        await waitFor(() =>
            expect(screen.getByLabelText(/edit reading of 2026-10-01/i)).toBeInTheDocument()
        );
    });

    it('pre-fills the form from the Reading it edits', async () => {
        detail.mockResolvedValue({ id: 1, title: 'Project Hail Mary', readings: [openReading] });

        renderPage();
        await openEditReading();

        expect(field('edit-record-start-date')?.value).toBe('2026-10-01');
        // An open Reading has no end, so the form offers no end-date control.
        expect(field('edit-record-end-date')).not.toBeInTheDocument();
        // Only a Completed Reading can be rated, so there is no rating control.
        expect(field('edit-record-rating')).not.toBeInTheDocument();
    });

    it('sends the edit to the reading route with the dates the form holds', async () => {
        detail.mockResolvedValue({ id: 1, title: 'Project Hail Mary', readings: [completedReading] });
        update.mockResolvedValue(undefined);

        renderPage();
        await openEditReading();

        typeInto('edit-record-end-date', '2026-10-20');
        fireEvent.click(editFormButton(/^save$/i));

        await waitFor(() => expect(update).toHaveBeenCalledTimes(1));
        // The status select cannot be driven in jsdom, so the Reading keeps the
        // status it was seeded with and takes the end date the form was given.
        expect(update).toHaveBeenCalledWith(12, {
            status: 'Completed',
            start_date: '2026-10-01',
            end_date: '2026-10-20',
            rating: 5,
        });
    });

    it('shows why the API refused the edit instead of swallowing it', async () => {
        detail.mockResolvedValue({ id: 1, title: 'Project Hail Mary', readings: [completedReading] });
        update.mockRejectedValue(new Error('HTTP 400: an end date is required when a Reading is Completed'));

        renderPage();
        await openEditReading();

        typeInto('edit-record-end-date', '');
        fireEvent.click(editFormButton(/^save$/i));

        await waitFor(() => expect(screen.getByText(/end date is required/i)).toBeInTheDocument());
    });

    it('closes the form when the edit is cancelled', async () => {
        detail.mockResolvedValue({ id: 1, title: 'Project Hail Mary', readings: [openReading] });

        renderPage();
        await openEditReading();

        fireEvent.click(editFormButton(/^cancel$/i));

        await waitFor(() =>
            expect(field('edit-record-start-date')).not.toBeInTheDocument()
        );
        expect(update).not.toHaveBeenCalled();
    });
});

describe('BookDetailPage book actions', () => {
    const plannedBook = {
        id: 1,
        title: 'Project Hail Mary',
        author: 'Andy Weir',
        is_planned: true,
        readings: [],
    };

    async function renderBook(book: Record<string, unknown>) {
        detail.mockResolvedValue(book as never);
        const { container } = renderPage();
        await waitFor(() =>
            expect(screen.getByRole('heading', { level: 1, name: String(book.title) })).toBeInTheDocument()
        );
        return container.querySelector('.book-actions') as HTMLElement;
    }

    it('offers Edit, Start Reading and Remove from reading list for a queued Book', async () => {
        const actions = await renderBook(plannedBook);

        expect(within(actions).getByText(/^edit$/i)).toBeInTheDocument();
        expect(within(actions).getByText(/start reading/i)).toBeInTheDocument();
        expect(within(actions).getByText(/remove from reading list/i)).toBeInTheDocument();
        expect(within(actions).queryByText(/^delete$/i)).not.toBeInTheDocument();
        expect(screen.queryByText('Delete this book?')).not.toBeInTheDocument();
    });

    it('starts a Reading from the Book page', async () => {
        await renderBook(plannedBook);

        fireEvent.click(button(/start reading/i));

        await waitFor(() => expect(start).toHaveBeenCalledWith(1));
        await waitFor(() => expect(detail).toHaveBeenCalledTimes(2));
    });

    it('removes the Book from the Reading List from the Book page', async () => {
        await renderBook(plannedBook);

        fireEvent.click(button(/remove from reading list/i));

        await waitFor(() => expect(removeFromList).toHaveBeenCalledWith(1));
        await waitFor(() => expect(detail).toHaveBeenCalledTimes(2));
    });

    it('offers Edit and Add to reading list for a Book not on the Reading List', async () => {
        const actions = await renderBook({ id: 1, title: 'Project Hail Mary', author: 'Andy Weir', readings: [] });

        expect(within(actions).getByText(/^edit$/i)).toBeInTheDocument();
        expect(within(actions).getByText(/add to reading list/i)).toBeInTheDocument();
        expect(within(actions).queryByText(/start reading/i)).not.toBeInTheDocument();
        expect(within(actions).queryByText(/^delete$/i)).not.toBeInTheDocument();
    });

    it('offers only Edit for a Book with an open Reading', async () => {
        const actions = await renderBook({
            id: 1,
            title: 'Project Hail Mary',
            author: 'Andy Weir',
            is_planned: false,
            readings: [openReading],
        });

        expect(within(actions).getByText(/^edit$/i)).toBeInTheDocument();
        expect(within(actions).queryByText(/start reading/i)).not.toBeInTheDocument();
        expect(within(actions).queryByText(/add to reading list/i)).not.toBeInTheDocument();
        expect(within(actions).queryByText(/remove from reading list/i)).not.toBeInTheDocument();
        expect(within(actions).queryByText(/^delete$/i)).not.toBeInTheDocument();
    });

    it('still lets a legacy queued Book with an open Reading leave the queue', async () => {
        const actions = await renderBook({
            id: 1,
            title: 'Project Hail Mary',
            author: 'Andy Weir',
            is_planned: true,
            readings: [openReading],
        });

        expect(within(actions).getByText(/^edit$/i)).toBeInTheDocument();
        expect(within(actions).getByText(/remove from reading list/i)).toBeInTheDocument();
        expect(within(actions).queryByText(/start reading/i)).not.toBeInTheDocument();
    });

    it('shows why starting a Reading was refused instead of failing silently', async () => {
        start.mockRejectedValueOnce(new Error('HTTP 400: a Reading cannot overlap another Reading of the same Book'));
        await renderBook(plannedBook);

        fireEvent.click(button(/start reading/i));

        expect(await screen.findByRole('alert')).toHaveTextContent(
            /^a Reading cannot overlap another Reading of the same Book$/
        );
        expect(detail).toHaveBeenCalledTimes(1);
    });

    it('uses a friendly fallback when starting a Reading fails for another reason', async () => {
        start.mockRejectedValueOnce(new Error('HTTP 500: Failed to start reading'));
        await renderBook(plannedBook);

        fireEvent.click(button(/start reading/i));

        expect(await screen.findByRole('alert')).toHaveTextContent(/^Failed to start reading$/);
    });

    it('uses a friendly fallback when updating the Reading List fails for another reason', async () => {
        addToList.mockRejectedValueOnce(new Error('Failed to fetch'));
        await renderBook({ id: 1, title: 'Project Hail Mary', author: 'Andy Weir', readings: [] });

        fireEvent.click(button(/add to reading list/i));

        expect(await screen.findByRole('alert')).toHaveTextContent(/^Failed to update the reading list$/);
    });

    it('starts a Reading only once while the request is in flight', async () => {
        let finishStart: (() => void) | undefined;
        start.mockImplementationOnce(
            () =>
                new Promise<void>((resolve) => {
                    finishStart = resolve;
                })
        );
        await renderBook(plannedBook);

        const startButton = button(/start reading/i);
        fireEvent.click(startButton);
        fireEvent.click(startButton);

        expect(start).toHaveBeenCalledTimes(1);
        expect(startButton).toBeDisabled();

        await act(async () => {
            finishStart?.();
        });
        await waitFor(() => expect(detail).toHaveBeenCalledTimes(2));
    });
});

describe('BookDetailPage delete reading', () => {
    it('deletes the Reading only after the reader confirms', async () => {
        detail.mockResolvedValue({ id: 1, title: 'Project Hail Mary', readings: [openReading] });
        remove.mockResolvedValue(undefined);

        renderPage();
        await waitFor(() =>
            expect(screen.getByLabelText(/delete reading of 2026-10-01/i)).toBeInTheDocument()
        );

        fireEvent.click(screen.getByLabelText(/delete reading of 2026-10-01/i));
        expect(remove).not.toHaveBeenCalled();

        fireEvent.click(dialogButton('Delete this reading?', /^delete$/i));

        await waitFor(() => expect(remove).toHaveBeenCalledWith(11));
    });

    it('leaves the Reading alone when the reader cancels', async () => {
        detail.mockResolvedValue({ id: 1, title: 'Project Hail Mary', readings: [openReading] });

        renderPage();
        await waitFor(() =>
            expect(screen.getByLabelText(/delete reading of 2026-10-01/i)).toBeInTheDocument()
        );

        fireEvent.click(screen.getByLabelText(/delete reading of 2026-10-01/i));
        fireEvent.click(dialogButton('Delete this reading?', /^cancel$/i));

        expect(remove).not.toHaveBeenCalled();
    });
});
