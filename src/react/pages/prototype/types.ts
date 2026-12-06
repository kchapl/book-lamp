/** PROTOTYPE — throwaway. The data each surface hands its variant. */
import type { Book, Reading } from '../../types';

/** The books surface: the page's filtered Books, plus every Reading for context. */
export interface BookSurfaceProps {
    books: Book[];
    history: Reading[];
}

/**
 * The readings surface: the page's Readings.
 *
 * The collection used to be passed as well, for a category badge. The reader
 * judged the category noise beside a Reading, so it is gone and the join with it.
 */
export interface ReadingSurfaceProps {
    history: Reading[];
}
