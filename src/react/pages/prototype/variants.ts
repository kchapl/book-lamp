/**
 * PROTOTYPE — throwaway. Delete this directory once a variant has been chosen.
 *
 * The model is settled (2026-12-06): one card per Book, one card per Reading, and
 * the reading surface is called Readings. What is still open is what a card
 * carries, so the prototype now runs two independent axes:
 *
 *   books     `?variant=`   A exhibit grid · B status lanes · C corner strip
 *   readings  `?readings=`  B big duration · D register · E date-led · F label card
 *
 * Ruled out by the verdict, and left in the branch history rather than here: the
 * index table and the dated chronicle (rows and lines, not cards) and the ledger
 * (one line per Reading).
 *
 * Issue #433's parts are pinned across every card, so the counts are comparable:
 * stars or a stopped badge in the same slot, Finished/Stopped wording rather than
 * Completed/Abandoned, day-month-year dates, a duration badge, a category badge.
 */

export const BOOK_VARIANTS = [
    { key: 'A', label: 'Exhibit grid' },
    { key: 'B', label: 'Status lanes' },
    { key: 'C', label: 'Corner strip' },
] as const;

export const READING_VARIANTS = [
    { key: 'B', label: 'Big duration' },
    { key: 'D', label: 'Register' },
    { key: 'E', label: 'Date-led' },
    { key: 'F', label: 'Label card' },
] as const;

export type BookVariantKey = (typeof BOOK_VARIANTS)[number]['key'];
export type ReadingVariantKey = (typeof READING_VARIANTS)[number]['key'];

/** Which surface a variant belongs to, and where it is kept. */
export type VariantAxis = 'books' | 'readings';

export function variantsFor(axis: VariantAxis): readonly { key: string; label: string }[] {
    return axis === 'books' ? BOOK_VARIANTS : READING_VARIANTS;
}
