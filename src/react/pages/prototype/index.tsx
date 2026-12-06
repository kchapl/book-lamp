/**
 * PROTOTYPE — throwaway.
 *
 * The plumbing shared by both surfaces: which variant to draw, and the one extra
 * fetch a surface needs from the other list.
 *
 * Those two hooks are a prototype shortcut with a production follow-up behind
 * them. The collection list says only that a Book has a Reading Status — not when
 * its current Reading started, ended, or what it was rated — and the Reading Log
 * carries no category for its Book. Rather than change two API payloads to try a
 * layout, the prototype fetches the other list and joins in the component. If a
 * layout wins, the fields it needs belong on the payload it renders: the current
 * Reading's dates and rating on `/api/books`, the category label on
 * `/api/history`.
 */
import React from 'react';
import './prototype.css';
import type { Book, Reading } from '../../types';
import { getBooks, getHistory } from '../../services/api';
import { useResource } from '../../hooks/useResource';
import type { BookVariantKey, ReadingVariantKey } from './variants';
import { StripBooks } from './VariantCornerStrip';
import { DateCardReadings } from './VariantDateCards';
import { LabelCardReadings } from './VariantLabelCards';
import { LanesBooks, RiverReadings } from './VariantLanesRiver';
import { RegisterReadings } from './VariantRegister';
import { ShelfBooks } from './VariantShelf';
import { PrototypeSwitcher } from './PrototypeSwitcher';

/** The collection, for the categories the Reading Log does not carry. */
export function usePrototypeBooks(enabled: boolean): Book[] {
    const load = async () => (await getBooks({})).books ?? [];
    const { data } = useResource(load, [enabled], {
        enabled,
        errorMessage: 'The prototype could not load the collection',
    });
    return data ?? [];
}

/** Every Reading, so a Book card can show how its current one ended. */
export function usePrototypeHistory(enabled: boolean): Reading[] {
    const load = async () => (await getHistory({})).history ?? [];
    const { data } = useResource(load, [enabled], {
        enabled,
        errorMessage: 'The prototype could not load the Reading Log',
    });
    return data ?? [];
}

/** My Books, drawn by the chosen variant. */
export const PrototypeBooks: React.FC<{
    variant: BookVariantKey;
    books: Book[];
    history: Reading[];
}> = ({ variant, books, history }) => {
    switch (variant) {
        case 'A':
            return <ShelfBooks books={books} history={history} />;
        case 'B':
            return <LanesBooks books={books} history={history} />;
        case 'C':
            return <StripBooks books={books} history={history} />;
    }
};

/** Readings, drawn by the chosen variant. */
export const PrototypeReadings: React.FC<{
    variant: ReadingVariantKey;
    history: Reading[];
    books: Book[];
}> = ({ variant, history, books }) => {
    switch (variant) {
        case 'B':
            return <RiverReadings history={history} books={books} />;
        case 'D':
            return <RegisterReadings history={history} books={books} />;
        case 'E':
            return <DateCardReadings history={history} books={books} />;
        case 'F':
            return <LabelCardReadings history={history} books={books} />;
    }
};

export { PrototypeSwitcher };
export { useBookVariant, useReadingVariant } from './usePrototypeVariant';
export type { BookVariantKey, ReadingVariantKey } from './variants';
