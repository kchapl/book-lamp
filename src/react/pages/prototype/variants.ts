/**
 * PROTOTYPE — throwaway. Delete this directory once a variant has been chosen.
 *
 * The model is settled (2026-12-06): one card per Book, one entry per Reading, and
 * the reading surface is called Readings. What is still open is what an entry
 * carries, so the prototype runs two independent axes:
 *
 *   books     `?variant=`   A exhibit grid · B status lanes · C corner strip
 *   readings  `?readings=`  A ledger · B big duration · D register · E date-led ·
 *                           F label card
 *
 * Ruled out by the verdict: on the readings axis the index table and the dated
 * chronicle were deleted earlier; the remaining five stay only so both axes can
 * still be compared.
 *
 * THE VERDICT (2026-12-06): both axes are settled. On the readings axis the reader
 * prefers A — the ledger, one line per Reading with no covers — over the cards. On
 * the books axis the reader prefers C — the corner strip, where the verdict sits on
 * the cover itself — over the exhibit grid (A) and the status lanes (B).
 *
 * So the shape to build is: books as a shelf of covers carrying their own outcome,
 * readings as a plain dated ledger.
 *
 * Issue #433's parts are pinned across every entry so the counts are comparable:
 * stars or a status badge in the same slot, day-month-year dates and a duration
 * badge. The badge keeps the app's words (In Progress, Abandoned) because it is
 * the status; the prose a card writes may be plainer (Finished, Stopped, Reading). Its category
 * badge lives on the book cards only: the reader judged a Book's category noise
 * beside a Reading, so no reading entry carries one.
 */

export const BOOK_VARIANTS = [
    { key: 'A', label: 'Exhibit grid' },
    { key: 'B', label: 'Status lanes' },
    { key: 'C', label: 'Corner strip' },
] as const;

export const READING_VARIANTS = [
    { key: 'A', label: 'Ledger' },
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
