/**
 * PROTOTYPE — throwaway. Delete this directory once a variant has been chosen.
 *
 * The question: should My Books be book-centric and History reading-centric, and
 * what should each look like? Every variant supplies both halves of the pair,
 * mounted on the existing `/books` and `/history` routes and switched with
 * `?variant=`.
 *
 *   A — Shelf & Ledger       covers and cards / a month-by-month ledger
 *   B — Lanes & River        status lanes of covers / a river of reading cards
 *   C — Index & Chronicle    a dense index with no covers / a dated spine
 *
 * THE VERDICT SO FAR, from the reader (2026-12-06): one card per Book on the
 * books surface, one card per Reading on the surface now called "Readings"
 * (the route stays `/history` until the rename is folded in). That rules out
 * C on both halves and points at B's card for a Reading. Still open: a Reading
 * card's density (B's card against A's ledger row, the same facts in a line),
 * and how the books surface is shelved (A's single grid against B's lanes).
 */

export const PROTOTYPE_VARIANTS = [
    { key: 'A', label: 'Shelf & Ledger' },
    { key: 'B', label: 'Lanes & River' },
    { key: 'C', label: 'Index & Chronicle' },
] as const;

export type VariantKey = (typeof PROTOTYPE_VARIANTS)[number]['key'];

export function isVariantKey(value: string | null): value is VariantKey {
    return PROTOTYPE_VARIANTS.some((variant) => variant.key === value);
}
