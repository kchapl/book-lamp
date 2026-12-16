/**
 * How a Reading is written down.
 *
 * Three things are pinned here: a date is day, month, year; a Reading states how
 * long it took; and its outcome — stars or a badge — sits in the same place every
 * time. The rules live here so My Books and Readings cannot drift apart about
 * them.
 *
 * The badge keeps the app's own status words (In Progress, Abandoned), because
 * it is the status. The sentence a card writes beside it is plainer prose —
 * "Finished 20 Mar 2024", "Reading since 1 Jun 2025" — where the reader is
 * telling themselves what happened rather than naming a status.
 */
import type { Reading } from '../types';
import { ABANDONED_STATUS, COMPLETED_STATUS, IN_PROGRESS_STATUS } from './status';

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

/**
 * The day a Reading sits under in a chronological view: the day it ended, or —
 * while it is still open — the day it started.
 */
export function anchorDate(reading: Pick<Reading, 'start_date' | 'end_date'>): string | undefined {
    return reading.end_date || reading.start_date;
}

/** A day at midnight, so a span between two dates is a whole number of days. */
function startOfDay(date: Date): Date {
    return new Date(date.getFullYear(), date.getMonth(), date.getDate());
}

/**
 * How long a Reading took, in whole days, counting its two ends.
 *
 * Both ends are taken at midnight: a finished Reading from its end date, and an
 * open one from the start of today rather than the current time, which would
 * otherwise round the span up by a day once the afternoon arrived. `today` is a
 * parameter so the number can be tested without the clock.
 */
export function durationDays(
    start?: string | null,
    end?: string | null,
    today = new Date()
): number | null {
    if (!start) return null;
    const from = new Date(`${start}T00:00:00`);
    const to = end ? new Date(`${end}T00:00:00`) : startOfDay(today);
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
    if (status === COMPLETED_STATUS) return 'Finished';
    if (status === ABANDONED_STATUS) return 'Stopped';
    return 'Reading';
}

/** A Reading's outcome as the sentence a card carries: "Finished 20 Mar 2024". */
export function outcomeSentence(reading?: Partial<Reading> | null): string | null {
    if (!reading || !reading.status) return null;
    const word = outcomeWord(reading.status);
    if (reading.status === IN_PROGRESS_STATUS) {
        return `${word} since ${dayMonthYear(reading.start_date)}`;
    }
    return `${word} ${dayMonthYear(reading.end_date)}`;
}

/**
 * How many Readings a Book has gathered, when it is more than one.
 *
 * A Book can be planned, started, abandoned and started again (see CONTEXT.md),
 * so a card has to be able to say it holds more than one attempt.
 */
export function readingCountLabel(count: number): string | null {
    return count > 1 ? `${count} readings` : null;
}

/**
 * Group items by a key, keeping the order they arrived in.
 *
 * Only consecutive items share a group: the Reading History arrives in the order
 * the chosen sort asked for, so a month that appears twice was not one stretch of
 * time.
 */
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
