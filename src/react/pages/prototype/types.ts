/** PROTOTYPE — throwaway. The data each surface hands its variant. */
import type { Book, Reading } from '../../types';

/** The books surface: the page's filtered Books, plus every Reading for context. */
export interface BookSurfaceProps {
    books: Book[];
    history: Reading[];
}

/** The readings surface: the page's Readings, plus the collection for categories. */
export interface ReadingSurfaceProps {
    history: Reading[];
    books: Book[];
}
