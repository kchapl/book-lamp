import React, { useState, useEffect, useRef } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
    lookupISBN,
    findBooksByTitleAuthor,
    discoverBooks,
    createBook,
} from '../services/api';
import AuthorRows from '../components/AuthorRows';
import { Button, TextField } from '../ui';
import type { Book, BookMatch } from '../types';
import { authorsOf, authorRowsFor } from '../utils/authors';
import type { Html5Qrcode } from 'html5-qrcode';

/** One row of the discovery list: the candidate, and what the row shows of it. */
interface DiscoveredRow {
    candidate: BookMatch;
    /** The main title the provider supplied. */
    title: string;
    /** The subtitle the provider supplied, when it separated the two. */
    subtitle?: string;
    author?: string;
    /** The ISBN this row would add, which is what a reader can check a copy against. */
    isbn?: string;
    /** Which of several otherwise identical records this row is. */
    copyLabel?: string;
}

/** What a successful lookup found, as the confirmation card states it. */
interface FoundBook {
    isbn: string;
    title: string;
    subtitle?: string;
    authors: string[];
    publisher?: string;
    publication_year?: number;
    thumbnail_url?: string;
    cover_url?: string;
    subjects?: Book['subjects'];
}

/** An ISBN as the metadata providers and the store use it: digits only. */
const normalizeIsbn = (value: string) => value.replace(/[-\s]/g, '');

/**
 * Describe discovery candidates so that no two rows read the same.
 *
 * A search answers with editions, and two editions of one work can agree on
 * every field a row shows — title, author, year, publisher — with only the ISBN
 * apart. Saying which ISBN a row would add is what lets a reader check it
 * against the copy in their hand, so an ISBN that differs is enough to tell two
 * rows apart. Numbering is left for records that agree on that as well, where
 * the row itself gives the reader nothing else.
 */
function describeCandidates(candidates: BookMatch[]): DiscoveredRow[] {
    const rows: DiscoveredRow[] = candidates.map((candidate) => ({
        candidate,
        title: candidate.title || '',
        subtitle: candidate.subtitle,
        author: candidate.author || (candidate.authors ?? []).join(', ') || undefined,
        isbn: candidate.isbn13,
    }));

    // Rows that would show the same thing are grouped by exactly what is
    // visible, the ISBN included, so a row is only numbered when the reader has
    // nothing else to tell it by.
    const groups = new Map<string, DiscoveredRow[]>();
    for (const row of rows) {
        const key = [
            row.title,
            row.subtitle ?? '',
            row.author ?? '',
            row.candidate.publication_year ?? '',
            row.candidate.publisher ?? '',
            row.isbn ?? '',
        ]
            .join('\u0000')
            .toLowerCase();
        const group = groups.get(key) ?? [];
        group.push(row);
        groups.set(key, group);
    }

    for (const group of groups.values()) {
        if (group.length < 2) continue;
        group.forEach((row, index) => {
            row.copyLabel = `Option ${index + 1} of ${group.length}`;
        });
    }

    return rows;
}

/** The API's reason for a 400 refusal, or the caller's friendly fallback. */
function refusalMessage(err: unknown, fallback: string): string {
    if (err instanceof Error) {
        const refusal = /^HTTP 400:\s*(.+)$/.exec(err.message);
        if (refusal) return refusal[1];
    }
    return fallback;
}

const AddBookPage: React.FC = () => {
    const navigate = useNavigate();
    const [searchParams] = useSearchParams();
    const [isbn, setIsbn] = useState(searchParams.get('isbn') || '');
    const [title, setTitle] = useState('');
    const [subtitle, setSubtitle] = useState('');
    // Authors are a list, one field each, the way the edit form states them:
    // a single field holding "A, B" is a display string, and reading it back
    // turns two people into one (or one person into a doubled name).
    const [authors, setAuthors] = useState<string[]>(['']);
    const [publisher, setPublisher] = useState('');
    const [year, setYear] = useState('');
    const [isbnError, setIsbnError] = useState<string | null>(null);
    const [isbnNotice, setIsbnNotice] = useState<string | null>(null);
    // The cover an ISBN lookup or a matched edition brought back, and the ISBN
    // it belongs to. It is kept apart from the typed fields so a partial result
    // still contributes one, and it is only sent for that ISBN: a lookup can
    // answer after the reader has moved on, and a scan replaces the ISBN
    // without clearing the previous image.
    const [cover, setCover] = useState<{
        isbn: string;
        thumbnail_url?: string;
        cover_url?: string;
    } | null>(null);
    // The subjects the lookup found, and the ISBN they belong to. They travel
    // with the same rule as the cover: only an answer for the ISBN being saved
    // may contribute, because a reader can edit the ISBN after the lookup.
    const [lookupSubjects, setLookupSubjects] = useState<{
        isbn: string;
        subjects: NonNullable<Book['subjects']>;
    } | null>(null);
    // What a scan or ISBN lookup found, shown where the reader is already
    // looking. The form stays out of the way until they ask for it, so nothing
    // fills behind the card and the page never reads as a scan that did nothing.
    const [found, setFound] = useState<FoundBook | null>(null);
    // Each action reports its own progress, so a button's label and busy state
    // change only for the work that button started.
    const [lookingUp, setLookingUp] = useState(false);
    const [addingFound, setAddingFound] = useState(false);
    const [findingIsbn, setFindingIsbn] = useState(false);
    const [saving, setSaving] = useState(false);
    const [showManualEntry, setShowManualEntry] = useState(false);
    // The manual form's own answers: an error about the form is read with the
    // form, next to the fields it names.
    const [formError, setFormError] = useState<string | null>(null);
    const [formNotice, setFormNotice] = useState<string | null>(null);
    // The editions a title-and-author search found. More than one means the
    // reader has to say which edition is theirs, so the choice is shown rather
    // than the first result being taken on their behalf.
    const [matches, setMatches] = useState<BookMatch[]>([]);
    // Books the free-text search found outside the collection. A reader who
    // does not have a Book yet needs to find it before they can add it, and
    // chooses from a list rather than having one guess made for them.
    const [discoverQuery, setDiscoverQuery] = useState('');
    const [discoveries, setDiscoveries] = useState<BookMatch[]>([]);
    const [discovering, setDiscovering] = useState(false);
    const [discoverError, setDiscoverError] = useState<string | null>(null);
    const [discoverNotice, setDiscoverNotice] = useState<string | null>(null);
    const [addingCandidate, setAddingCandidate] = useState<string | null>(null);
    const [scanning, setScanning] = useState(false);
    const [scannerError, setScannerError] = useState<string | null>(null);
    const scannerRef = useRef<HTMLDivElement>(null);
    const html5QrCodeRef = useRef<Html5Qrcode | null>(null);
    const discoverRequest = useRef(0);
    const isbnRef = useRef(isbn);
    // One action owns the page at a time. The scanner and a pending request hold
    // the callbacks they started with, so they read this ref rather than a
    // value from the render that began them.
    const busyRef = useRef(false);
    const manualRef = useRef<HTMLElement>(null);
    // Bumped by every reveal of the form, so asking for it again while it is
    // already open still brings it into view.
    const [revealCount, setRevealCount] = useState(0);
    // Whether the reveal that just happened should also move the cursor.
    const revealFocus = useRef(false);

    /** The Authors the reader has actually named, in the order they typed them. */
    const namedAuthors = () => authors.map((name) => name.trim()).filter(Boolean);

    /**
     * Open the details form, counting a reveal even when it is already open.
     *
     * `focusTitle` is for a reveal the reader asked for. A reveal that follows
     * an answer only brings the form into view: by then the reader may be typing
     * in another field, and moving the cursor would take their keystrokes.
     */
    const revealManualEntry = (focusTitle = false) => {
        revealFocus.current = focusTitle;
        setShowManualEntry(true);
        setRevealCount((count) => count + 1);
    };

    /** Claim the page for one action; a second action waits until it is done. */
    const claimPage = () => {
        if (busyRef.current) return false;
        busyRef.current = true;
        return true;
    };

    /** Set the ISBN, keeping the latest one for lookups that answer in flight. */
    const changeIsbn = (value: string) => {
        isbnRef.current = value;
        setIsbn(value);
    };

    useEffect(() => {
        const initialIsbn = searchParams.get('isbn');
        if (initialIsbn) {
            changeIsbn(initialIsbn);
            handleLookup(initialIsbn);
        }
    }, [searchParams]);

    // The form opens below the search, so each reveal brings it into view and
    // puts the cursor in it. A form that opens off-screen reads as a button
    // that did nothing.
    useEffect(() => {
        if (revealCount === 0) return;
        // Do not move the page under a reader who has started working in another
        // control: an answer that arrives late must not scroll their field away.
        const active = document.activeElement;
        const readerIsElsewhere = Boolean(
            active && active !== document.body && !manualRef.current?.contains(active)
        );
        if (revealFocus.current || !readerIsElsewhere) {
            manualRef.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' });
        }
        if (revealFocus.current) document.getElementById('title')?.focus();
    }, [revealCount]);

    const startScanner = async () => {
        // Ensure scanner element is present; no early exit
        setScanning(true);
        setScannerError(null);
        
        try {
            // Load the barcode scanner lib lazily (~300KB) only when actually scanning
            const { Html5Qrcode } = await import('html5-qrcode');
            const html5QrCode = new Html5Qrcode('scanner-reader');
            html5QrCodeRef.current = html5QrCode;
            
            await html5QrCode.start(
                { facingMode: 'environment' },
                {
                    fps: 10,
                    qrbox: { width: 250, height: 150 }
                },
                (decodedText) => {
                    // A scan is a lookup of a new ISBN, so a busy page ignores it
                    // whole: changing the ISBN alone would leave a card or a save
                    // for one book carrying another book's number.
                    if (busyRef.current) {
                        stopScanner();
                        return;
                    }
                    changeIsbn(decodedText);
                    handleLookup(decodedText);
                    stopScanner();
                },
                () => {}
            );
        } catch (err) {
            console.error('Scanner error:', err);
            setScannerError('Failed to start camera. Please ensure camera permissions are granted.');
            setScanning(false);
        }
    };

    const stopScanner = async () => {
        if (html5QrCodeRef.current) {
            try {
                await html5QrCodeRef.current.stop();
                html5QrCodeRef.current = null;
            } catch (err) {
                console.error('Error stopping scanner:', err);
            }
        }
        setScanning(false);
    };

    const handleLookup = async (isbnToLookup: string) => {
        if (!isbnToLookup.trim()) return;
        
        const cleanIsbn = normalizeIsbn(isbnToLookup);
        // An answer is only about the ISBN it was asked for: the reader may have
        // moved on while it was in flight.
        const superseded = () => normalizeIsbn(isbnRef.current) !== cleanIsbn;
        if (cleanIsbn.length !== 10 && cleanIsbn.length !== 13) {
            setIsbnError('Please enter a valid 10 or 13 digit ISBN');
            return;
        }

        if (!claimPage()) return;
        setLookingUp(true);
        setIsbnError(null);
        setIsbnNotice(null);
        // The form's last answer was about the book the reader has moved on
        // from, so it goes with the ISBN they replaced.
        setFormError(null);
        setFormNotice(null);
        // An earlier answer is about an ISBN the reader has finished with.
        setFound(null);

        try {
            const book = await lookupISBN(cleanIsbn);
            if (superseded()) return;
            if (book) {
                // A cover is worth keeping even when the providers know no title
                // or author for the edition: the Book would otherwise be stored
                // without the image that was available before anything was typed.
                setCover({
                    isbn: cleanIsbn,
                    thumbnail_url: book.thumbnail_url ?? undefined,
                    cover_url: book.cover_url ?? undefined,
                });
                setLookupSubjects(book.subjects?.length ? { isbn: cleanIsbn, subjects: book.subjects } : null);
            }
            const foundAuthors = authorsOf(book ?? { authors: [], author: '' });
            if (book && book.title && foundAuthors.length > 0) {
                setFound({
                    isbn: cleanIsbn,
                    title: book.title,
                    subtitle: book.subtitle,
                    authors: foundAuthors,
                    publisher: book.publisher,
                    publication_year: book.publication_year,
                    thumbnail_url: book.thumbnail_url,
                    cover_url: book.cover_url,
                    subjects: book.subjects,
                });
            } else {
                const hasMetadata = Boolean(
                    book &&
                        (book.title ||
                            book.subtitle ||
                            book.publisher ||
                            book.publication_year ||
                            foundAuthors.length > 0)
                );
                // A partial answer still contributes what it knows; the reader
                // completes the rest in the form rather than retyping the title.
                // A cover-only answer knows no fields, so the ones already typed
                // stay as they are.
                if (book && hasMetadata) {
                    setTitle(book.title || '');
                    setSubtitle(book.subtitle || '');
                    setAuthors(authorRowsFor(book));
                    setPublisher(book.publisher || '');
                    setYear(book.publication_year ? String(book.publication_year) : '');
                }
                setIsbnNotice(
                    hasMetadata
                        ? 'Found some details for that ISBN. Fill in the rest below.'
                        : book?.thumbnail_url || book?.cover_url
                          ? 'Found a cover for that ISBN. Fill in the title and author below.'
                          : 'No details found for that ISBN. Fill them in below.'
                );
                revealManualEntry();
            }
        } catch (err) {
            console.error('Lookup error:', err);
            // A failure for a replaced ISBN is not a failure of the one now in
            // the field, so it must not report it or open manual entry for it.
            if (superseded()) return;
            setIsbnNotice('Could not look up that ISBN. Fill the details in below.');
            revealManualEntry();
        } finally {
            setLookingUp(false);
            busyRef.current = false;
        }
    };

    /** Add the Book exactly as the card states it, and open it. */
    const handleAddFound = async () => {
        if (!found) return;
        if (!claimPage()) return;
        setAddingFound(true);
        setIsbnError(null);

        try {
            const book = await createBook({
                title: found.title,
                subtitle: found.subtitle,
                authors: found.authors,
                isbn: found.isbn,
                publisher: found.publisher,
                publication_year: found.publication_year,
                thumbnail_url: found.thumbnail_url,
                cover_url: found.cover_url,
                subjects: found.subjects,
            });
            navigate(`/books/${book.id}`);
        } catch (err) {
            console.error('Failed to create book:', err);
            setIsbnError(refusalMessage(err, 'Failed to add that book. Edit the details and try again.'));
        } finally {
            setAddingFound(false);
            busyRef.current = false;
        }
    };

    /** Hand the card's details to the form, which is where a detail is corrected. */
    const handleEditFound = () => {
        if (!found) return;
        setTitle(found.title);
        setSubtitle(found.subtitle || '');
        // The form states one Author per row, so the card's names hand over
        // as separate rows rather than one joined display string.
        setAuthors(found.authors.length > 0 ? found.authors : ['']);
        setPublisher(found.publisher || '');
        setYear(found.publication_year ? String(found.publication_year) : '');
        setFormError(null);
        setFormNotice(null);
        revealManualEntry(true);
        setFound(null);
    };

    /** Ask the metadata providers which editions match the title and author. */
    const searchByTitleAuthor = async (): Promise<BookMatch[]> =>
        findBooksByTitleAuthor(title.trim(), namedAuthors().join(', '));

    /** Fill the form from a matched edition, ISBN included. */
    const applyMatch = (match: BookMatch) => {
        if (match.isbn13) {
            const matchIsbn = normalizeIsbn(match.isbn13);
            changeIsbn(match.isbn13);
            // The image and subjects belong to the edition just chosen, not to
            // an ISBN the reader had typed before the match.
            setCover({
                isbn: matchIsbn,
                thumbnail_url: match.thumbnail_url ?? undefined,
                cover_url: match.cover_url ?? undefined,
            });
            setLookupSubjects(match.subjects?.length ? { isbn: matchIsbn, subjects: match.subjects } : null);
        }
        if (match.title) setTitle(match.title);
        setSubtitle(match.subtitle || '');
        const matchedAuthors = authorsOf(match);
        if (matchedAuthors.length > 0) setAuthors(authorRowsFor(match));
        if (match.publisher) setPublisher(match.publisher);
        if (match.publication_year) setYear(String(match.publication_year));
        setMatches([]);
        setFormError(null);
        // The match states a new ISBN, so a complaint about the old one is done.
        setIsbnError(null);
        setIsbnNotice(null);
        setFormNotice(`Matched “${match.title}”. The ISBN is filled in.`);
    };

    /**
     * The ISBN lookup the add form can do without an ISBN.
     *
     * The button exists so the reader can see the search happen before they
     * submit; submitting with a blank ISBN runs the same search.
     */
    const handleFindIsbn = async () => {
        setFormError(null);
        setFormNotice(null);
        setMatches([]);
        // A complaint about the ISBN the reader typed is done once the search
        // for an ISBN begins: the search answers the same question.
        setIsbnError(null);
        setIsbnNotice(null);

        if (!title.trim() || namedAuthors().length === 0) {
            setFormError('Enter a title and an author, and the ISBN can be found from them.');
            return;
        }

        if (!claimPage()) return;
        setFindingIsbn(true);

        try {
            const found = (await searchByTitleAuthor()).filter((match) => match.isbn13);
            if (found.length === 1) {
                applyMatch(found[0]);
            } else if (found.length > 1) {
                setMatches(found);
                setFormNotice('Several editions match. Choose the one you mean.');
            } else {
                setFormError('No matching book found. Check the spelling, or type the ISBN.');
            }
        } catch (err) {
            console.error('Title and author lookup error:', err);
            setFormError('Could not search by title and author. Type the ISBN instead.');
        } finally {
            setFindingIsbn(false);
            busyRef.current = false;
        }
    };

    /** Find candidate Books the reader does not already have, by title or author. */
    const handleDiscover = async () => {
        const query = discoverQuery.trim();
        if (!query) {
            setDiscoverError('Enter a title or an author to search for.');
            return;
        }
        // Enter can fire while an earlier search is still in flight. Each
        // request takes the next id and only the newest id may paint, so the
        // query the reader asked for last always wins and a stale answer is
        // dropped rather than shown under the current query.
        const requestId = ++discoverRequest.current;
        setDiscovering(true);
        setDiscoverError(null);
        setDiscoverNotice(null);
        setDiscoveries([]);

        try {
            const found = await discoverBooks(query);
            if (requestId !== discoverRequest.current) return;
            if (found.length === 0) {
                setDiscoverNotice(
                    `No books found for “${query}”. Check the spelling, or add one by ISBN below.`
                );
            } else {
                setDiscoveries(found);
            }
        } catch (err) {
            if (requestId !== discoverRequest.current) return;
            console.error('Book discovery error:', err);
            // A provider failure is not an empty result: say the search could
            // not run, and leave the ISBN and manual paths in view.
            setDiscoverError('Could not search for books right now. Try again, or add one by ISBN below.');
        } finally {
            // A stale request must not clear the spinner: the newer search that
            // replaced it is still running and owns that state.
            if (requestId === discoverRequest.current) {
                setDiscovering(false);
            }
        }
    };

    /** The inner input of a Material field is in its shadow root, so Enter does
     *  not submit the form itself: the key is handled here. */
    const handleDiscoverKeyDown = (event: React.KeyboardEvent<HTMLElement>) => {
        if (event.key !== 'Enter') return;
        event.preventDefault();
        handleDiscover();
    };

    /**
     * Add a candidate in one action. The endpoint queues the new Book, which is
     * what the button promises, and de-duplicates on ISBN.
     */
    const handleChooseCandidate = async (candidate: BookMatch) => {
        const key = candidate.isbn13 || `${candidate.title}-${candidate.publication_year}`;
        setAddingCandidate(key);
        setDiscoverError(null);

        try {
            const book = await createBook({
                title: candidate.title,
                subtitle: candidate.subtitle,
                author: candidate.author,
                authors: candidate.authors,
                isbn: candidate.isbn13,
                publication_year: candidate.publication_year,
                thumbnail_url: candidate.thumbnail_url,
                cover_url: candidate.cover_url,
                publisher: candidate.publisher,
                description: candidate.description,
                subjects: candidate.subjects,
            });
            if (book.id) {
                navigate(`/books/${book.id}`);
            }
        } catch (err) {
            console.error('Failed to add discovered book:', err);
            setDiscoverError(
                refusalMessage(
                    err,
                    `Could not add “${candidate.title}” to your Reading List. Please try again.`
                )
            );
        } finally {
            setAddingCandidate(null);
        }
    };

    const handleSubmit = async (e: React.FormEvent) => {
        e.preventDefault();

        const names = namedAuthors();
        setFormError(null);
        setFormNotice(null);
        if (!title.trim() || names.length === 0) {
            setFormError(
                !title.trim() && names.length === 0
                    ? 'A title and an author are required before the Book can be saved.'
                    : !title.trim()
                      ? 'A title is required before the Book can be saved.'
                      : 'An author is required before the Book can be saved.'
            );
            // The invalid field is the one with focus, so the error is read with
            // it rather than announced from above the form.
            document.getElementById(title.trim() ? 'author-0' : 'title')?.focus();
            return;
        }

        if (!claimPage()) return;
        setSaving(true);

        try {
            let isbnToUse = normalizeIsbn(isbn);
            // Only a cover looked up for this ISBN may be sent: one left behind
            // by an earlier ISBN is another edition's image.
            const usableCover = cover && normalizeIsbn(cover.isbn) === isbnToUse ? cover : null;
            const usableSubjects =
                lookupSubjects && normalizeIsbn(lookupSubjects.isbn) === isbnToUse ? lookupSubjects.subjects : undefined;
            let details: Partial<Book> = {
                title: title.trim(),
                subtitle: subtitle.trim() || undefined,
                authors: names,
                publisher: publisher.trim() || undefined,
                publication_year: year ? parseInt(year, 10) || undefined : undefined,
                thumbnail_url: usableCover?.thumbnail_url,
                cover_url: usableCover?.cover_url,
                subjects: usableSubjects,
            };

            if (!isbnToUse) {
                // A Book is identified by its ISBN, but the reader is not asked to
                // find it themselves: the title and author they already typed are
                // what the lookup needs, so it runs here and fills the ISBN in.
                const found = (await searchByTitleAuthor()).filter((match) => match.isbn13);
                if (found.length === 1) {
                    const match = found[0];
                    isbnToUse = match.isbn13 as string;
                    applyMatch(match);
                    // `applyMatch` above already gave the form these names; this
                    // is the payload for the Book it just matched.
                    const foundAuthors = authorsOf(match);
                    details = {
                        title: (match.title || details.title || '').trim(),
                        subtitle: match.subtitle || details.subtitle,
                        authors: foundAuthors.length > 0 ? foundAuthors : names,
                        publisher: match.publisher || details.publisher,
                        publication_year: match.publication_year ?? details.publication_year,
                        thumbnail_url: match.thumbnail_url ?? undefined,
                        cover_url: match.cover_url ?? undefined,
                        subjects: match.subjects,
                    };
                } else if (found.length > 1) {
                    setMatches(found);
                    setFormError('Several books match that title and author. Choose the one you mean.');
                    return;
                } else {
                    setFormError(
                        'No matching book found for that title and author. Check the spelling, or type the ISBN.'
                    );
                    return;
                }
            }

            // The endpoint puts the Book in the reading list itself, so the
            // create is the only request.
            const book = await createBook({ ...details, isbn: isbnToUse });

            navigate(`/books/${book.id}`);
        } catch (err) {
            console.error('Failed to create book:', err);
            setFormError(refusalMessage(err, 'Failed to create book'));
        } finally {
            setSaving(false);
            busyRef.current = false;
        }
    };

    // The form is on screen only while the reader has asked for it and no found
    // card has taken its place, so the control that opens it says what is true.
    const manualEntryOpen =
        !found && (showManualEntry || title.trim() !== '' || namedAuthors().length > 0);

    return (
        <div className="add-book-page">
            <h1>Add a Book</h1>
            <p className="page-lead">
                Look up the ISBN, find the book by title or author, or type the details
                yourself.
            </p>

            <section className="isbn-section" aria-labelledby="isbn-heading">
                <h2 id="isbn-heading" className="section-heading">
                    Add by ISBN
                </h2>
                <p className="section-lead">
                    The ISBN is the quickest way to identify a Book, and the only way to be
                    sure of the edition.
                </p>
                <TextField
                    id="isbn"
                    label="ISBN (optional)"
                    placeholder="Enter ISBN (10 or 13 digits)"
                    value={isbn}
                    onValueChange={changeIsbn}
                    supportingText="No ISBN? The title and author form below can find it for you."
                />
                <div className="isbn-actions">
                    <Button
                        variant="filled"
                        onClick={() => handleLookup(isbn)}
                        disabled={lookingUp || saving || findingIsbn || addingFound}
                        aria-busy={lookingUp ? 'true' : undefined}
                    >
                        {lookingUp ? 'Looking up...' : 'Lookup ISBN'}
                    </Button>
                    <Button
                        variant="tonal"
                        icon="camera"
                        onClick={scanning ? stopScanner : startScanner}
                        // Stopping the camera is always available: a request in
                        // flight must not leave it running with no way to stop it.
                        disabled={!scanning && (saving || findingIsbn || lookingUp)}
                    >
                        {scanning ? 'Stop Scanner' : 'Scan Barcode'}
                    </Button>
                    <Button
                        variant="text"
                        aria-expanded={manualEntryOpen ? 'true' : 'false'}
                        aria-controls="manual-entry"
                        onClick={() => {
                            setFound(null);
                            revealManualEntry(true);
                        }}
                    >
                        Enter title &amp; author
                    </Button>
                </div>

                <div className="scanner-container" style={{ display: scanning ? 'block' : 'none' }}>
                    <div id="scanner-reader" ref={scannerRef}></div>
                </div>

                {(scannerError || isbnError || isbnNotice) && (
                    <div className="feedback">
                        {scannerError && (
                            <p className="error-message" role="alert">
                                {scannerError}
                            </p>
                        )}
                        {isbnError && (
                            <p className="error-message" role="alert">
                                {isbnError}
                            </p>
                        )}
                        {isbnNotice && (
                            <p className="lookup-notice" role="status">
                                {isbnNotice}
                            </p>
                        )}
                    </div>
                )}

                {found && (
                    <div className="lookup-card" role="group" aria-label={`Found ${found.title}`}>
                        {found.thumbnail_url || found.cover_url ? (
                            <img
                                className="lookup-card-cover"
                                src={found.thumbnail_url || found.cover_url}
                                alt=""
                            />
                        ) : (
                            <div className="lookup-card-cover lookup-card-placeholder">📖</div>
                        )}
                        <div className="lookup-card-details">
                            <p className="lookup-card-kicker">Found this book</p>
                            <h2 className="lookup-card-title">{found.title}</h2>
                            {found.subtitle && <p className="lookup-card-subtitle">{found.subtitle}</p>}
                            <p className="lookup-card-author">{found.authors.join(', ')}</p>
                            <p className="book-identity">ISBN {found.isbn}</p>
                        </div>
                        <div className="lookup-card-actions">
                            <Button
                                variant="filled"
                                onClick={handleAddFound}
                                disabled={addingFound}
                                aria-busy={addingFound ? 'true' : undefined}
                            >
                                {addingFound ? 'Adding...' : 'Add this book'}
                            </Button>
                            <Button
                                variant="text"
                                onClick={handleEditFound}
                                disabled={addingFound}
                            >
                                Edit details
                            </Button>
                        </div>
                    </div>
                )}
            </section>

            <div className="discover-section">
                <h2 className="section-heading">Find a book</h2>
                <p className="section-info">
                    Search by title or author to find a book you have not logged yet.
                </p>
                <form
                    className="discover-form"
                    onSubmit={(event) => {
                        event.preventDefault();
                        handleDiscover();
                    }}
                >
                    <TextField
                        id="discover-query"
                        label="Title or author"
                        type="search"
                        placeholder="e.g. Piranesi, or Susanna Clarke"
                        value={discoverQuery}
                        onValueChange={setDiscoverQuery}
                        onKeyDown={handleDiscoverKeyDown}
                    />
                    <Button
                        variant="filled"
                        icon="search"
                        onClick={handleDiscover}
                        disabled={discovering}
                    >
                        {discovering ? 'Searching...' : 'Search'}
                    </Button>
                </form>

                {discoverError && (
                    <p className="error-message" role="alert">
                        {discoverError}
                    </p>
                )}
                {discoverNotice && (
                    <p className="lookup-notice" role="status">
                        {discoverNotice}
                    </p>
                )}

                {discoveries.length > 0 && (
                    <div className="book-list">
                        {describeCandidates(discoveries).map((row, index) => {
                            const candidate = row.candidate;
                            const key =
                                candidate.isbn13 || `${candidate.title}-${candidate.publication_year}`;
                            const details = [
                                row.author,
                                candidate.publication_year,
                                candidate.publisher,
                            ]
                                .filter(
                                    (value) =>
                                        value !== undefined && value !== null && value !== ''
                                )
                                .join(' · ');
                            const identity = [
                                row.isbn ? `ISBN ${row.isbn}` : undefined,
                                row.copyLabel,
                            ]
                                .filter(Boolean)
                                .join(' · ');
                            return (
                                <div key={`${key}-${index}`} className="book-item">
                                    {candidate.thumbnail_url ? (
                                        <img src={candidate.thumbnail_url} alt="" />
                                    ) : (
                                        <div className="book-placeholder">📖</div>
                                    )}
                                    <div className="book-info">
                                        <div className="book-title">{row.title}</div>
                                        {row.subtitle && (
                                            <div className="book-subtitle">{row.subtitle}</div>
                                        )}
                                        <div className="section-info">{details}</div>
                                        {identity && (
                                            <div className="book-identity">{identity}</div>
                                        )}
                                    </div>
                                    <Button
                                        variant="filled"
                                        onClick={() => handleChooseCandidate(candidate)}
                                        disabled={addingCandidate === key}
                                    >
                                        {addingCandidate === key
                                            ? 'Adding...'
                                            : 'Add to reading list'}
                                    </Button>
                                </div>
                            );
                        })}
                    </div>
                )}
            </div>

            {manualEntryOpen && (
                <section
                    id="manual-entry"
                    ref={manualRef}
                    className="manual-entry-section"
                    aria-labelledby="manual-heading"
                >
                    <h2 id="manual-heading" className="section-heading">
                        Enter the details yourself
                    </h2>
                    <p className="section-lead">
                        Only know the title and author? Leave the ISBN blank: adding the Book will
                        look for a matching edition and use its ISBN.
                    </p>
                    <form
                        onSubmit={handleSubmit}
                        className="add-book-form"
                        aria-labelledby="manual-heading"
                    >
                        <TextField
                            id="title"
                            label="Title"
                            required
                            value={title}
                            onValueChange={setTitle}
                        />

                        <TextField
                            id="subtitle"
                            label="Subtitle (optional)"
                            value={subtitle}
                            onValueChange={setSubtitle}
                        />

                        <AuthorRows idPrefix="author" authors={authors} onChange={setAuthors} />

                        <TextField
                            id="publisher"
                            label="Publisher"
                            value={publisher}
                            onValueChange={setPublisher}
                        />

                        <TextField
                            id="year"
                            label="Publication Year"
                            type="number"
                            value={year}
                            onValueChange={setYear}
                            min="1000"
                            max={new Date().getFullYear()}
                        />

                        {matches.length > 0 && (
                            <div className="book-matches">
                                <p className="section-info">Which edition is yours?</p>
                                <div className="book-list">
                                    {matches.map((match) => (
                                        <div key={match.isbn13} className="book-item">
                                            {match.thumbnail_url ? (
                                                <img src={match.thumbnail_url} alt={match.title} />
                                            ) : (
                                                <div className="book-placeholder">📖</div>
                                            )}
                                            <div className="book-info">
                                                <div className="book-title">{match.title}</div>
                                                {match.subtitle && (
                                                    <div className="book-subtitle">{match.subtitle}</div>
                                                )}
                                                <div className="section-info">
                                                    {[match.author, match.publication_year, match.publisher, match.isbn13]
                                                        .filter((value) => value !== undefined && value !== null && value !== '')
                                                        .join(' · ')}
                                                </div>
                                            </div>
                                            <Button
                                                variant="outlined"
                                                onClick={() => applyMatch(match)}
                                            >
                                                Use this
                                            </Button>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        )}

                        {(formError || formNotice) && (
                            <div className="feedback">
                                {formError && (
                                    <p className="error-message" role="alert">
                                        {formError}
                                    </p>
                                )}
                                {formNotice && (
                                    <p className="lookup-notice" role="status">
                                        {formNotice}
                                    </p>
                                )}
                            </div>
                        )}

                        <div className="form-actions">
                            <Button
                                variant="tonal"
                                onClick={handleFindIsbn}
                                disabled={findingIsbn || saving || lookingUp}
                                aria-busy={findingIsbn ? 'true' : undefined}
                            >
                                {findingIsbn ? 'Searching...' : 'Find ISBN from title & author'}
                            </Button>
                            <Button
                                type="submit"
                                disabled={saving || findingIsbn || lookingUp || addingFound}
                                aria-busy={saving ? 'true' : undefined}
                            >
                                {saving ? 'Adding...' : isbn.trim() ? 'Add Book' : 'Find ISBN & Add Book'}
                            </Button>
                        </div>
                    </form>
                </section>
            )}
        </div>
    );
};

export default AddBookPage;
