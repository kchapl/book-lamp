/**
 * PROTOTYPE — throwaway. The date, duration and wording rules issue #433 asks
 * for, in one place so the three variants agree about them.
 */
import type { Book, Reading } from '../../types';

/**
 * A date as day, month, year — "20 Mar 2024".
 *
 * Pinned to en-GB rather than the machine's locale: the ordering is part of the
 * label, and a reader whose locale writes "Mar 20, 2024" should still see the
 * day first.
 */
export function dayMonthYear(iso?: string | null): string {
    if (!iso) return '';
    const date = new Date(`${iso}T00:00:00`);
    if (Number.isNaN(date.getTime())) return iso;
    return date.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
}

/** Just the month and year, for the ledger's group headings. */
export function monthYear(iso?: string | null): string {
    if (!iso) return '';
    const date = new Date(`${iso}T00:00:00`);
    if (Number.isNaN(date.getTime())) return iso;
    return date.toLocaleDateString('en-GB', { month: 'long', year: 'numeric' });
}

/** Just the year, for the river and the chronicle. */
export function yearOf(iso?: string | null): string {
    return iso ? iso.slice(0, 4) : '';
}

/**
 * How long a Reading took, in whole days, counting its two ends.
 *
 * An open Reading is measured against today, so it reads as "so far".
 * `today` is a parameter so the number can be tested without the clock.
 */
export function durationDays(start?: string | null, end?: string | null, today = new Date()): number | null {
    if (!start) return null;
    const from = new Date(`${start}T00:00:00`);
    const to = end ? new Date(`${end}T00:00:00`) : today;
    if (Number.isNaN(from.getTime()) || Number.isNaN(to.getTime())) return null;
    const days = Math.round((to.getTime() - from.getTime()) / 86_400_000);
    return days >= 0 ? days + 1 : null;
}

export function durationLabel(days: number | null): string {
    if (days === null) return '';
    return days === 1 ? '1 day' : `${days} days`;
}

/** The word a Reading's status is spoken as: Finished, Stopped, Reading. */
export function outcomeWord(status?: string): 'Finished' | 'Stopped' | 'Reading' {
    if (status === 'Completed') return 'Finished';
    if (status === 'Abandoned') return 'Stopped';
    return 'Reading';
}

/**
 * The day a Reading sits under in a chronological view: the day it ended, or —
 * while it is still open — the day it started.
 */
export function anchorDate(reading: Reading): string | undefined {
    return reading.end_date || reading.start_date;
}

/**
 * A Book's category as a label.
 *
 * The list endpoint carries the raw value and the detail endpoint the derived
 * label, so both are accepted; only the first segment of a full value
 * ("Fiction / Fantasy") is used, which is what the collection's filter counts by.
 */
export function categoryOf(book?: Partial<Book>): string | undefined {
    const label = book?.bisac_category_label || book?.bisac_category?.split('/')[0];
    const trimmed = label?.trim();
    return trimmed || undefined;
}

/**
 * The Reading that currently represents each Book (see CONTEXT.md: the one that
 * started latest, added last breaking a tie).
 */
export function currentReadings(history: Reading[]): Map<number, Reading> {
    const current = new Map<number, Reading>();
    for (const reading of history) {
        const incumbent = current.get(reading.book_id);
        const key = `${reading.start_date ?? ''}|${String(reading.id).padStart(12, '0')}`;
        const incumbentKey = incumbent
            ? `${incumbent.start_date ?? ''}|${String(incumbent.id).padStart(12, '0')}`
            : '';
        if (!incumbent || key > incumbentKey) current.set(reading.book_id, reading);
    }
    return current;
}

/**
 * How many Readings each Book has gathered.
 *
 * A Book can be planned, started, abandoned and started again (see CONTEXT.md),
 * so a book card has to be able to say it holds more than one attempt.
 */
export function readingCounts(history: Reading[]): Map<number, number> {
    const counts = new Map<number, number>();
    for (const reading of history) {
        counts.set(reading.book_id, (counts.get(reading.book_id) ?? 0) + 1);
    }
    return counts;
}

/** "2 readings", or null for the usual single attempt. */
export function readingsLabel(count: number): string | null {
    return count > 1 ? `${count} readings` : null;
}

/** Every Book's category, by id, for a page that only fetched Readings. */
export function categoriesByBook(books: Book[]): Map<number, string> {
    const categories = new Map<number, string>();
    for (const book of books) {
        const category = categoryOf(book);
        if (category) categories.set(book.id, category);
    }
    return categories;
}

/** A Reading's outcome as the sentence a card carries: "Finished 20 Mar 2024". */
export function outcomeSentence(reading?: Reading): string | null {
    if (!reading) return null;
    const word = outcomeWord(reading.status);
    if (reading.status === 'In Progress') return `${word} since ${dayMonthYear(reading.start_date)}`;
    return `${word} ${dayMonthYear(reading.end_date)}`;
}

/** Group items by a key, keeping the order they arrived in. */
export function groupedBy<T>(items: T[], keyOf: (item: T) => string): { key: string; items: T[] }[] {
    const groups: { key: string; items: T[] }[] = [];
    for (const item of items) {
        const key = keyOf(item);
        const last = groups[groups.length - 1];
        if (last && last.key === key) {
            last.items.push(item);
        } else {
            groups.push({ key, items: [item] });
        }
    }
    return groups;
}
