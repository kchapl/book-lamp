import type { Book } from '../types';

/**
 * A Book's Authors as a list.
 *
 * The list is the representation; `author` is the display string kept for
 * payloads that predate it and for the shapes a provider answers with. Reading
 * one into the other happens here, once, so the add and edit forms cannot
 * disagree about which of the two they trust.
 */
export function authorsOf(source: Pick<Book, 'authors' | 'author'>): string[] {
    return source.authors?.length ? source.authors : source.author ? [source.author] : [];
}

/**
 * The rows a form starts with, which is never no rows at all.
 *
 * A payload that predates the list carries only the display string; that one
 * name still gets a row, so old data can be edited rather than blocked.
 */
export function authorRowsFor(source: Pick<Book, 'authors' | 'author'>): string[] {
    const names = authorsOf(source);
    return names.length > 0 ? names : [''];
}
