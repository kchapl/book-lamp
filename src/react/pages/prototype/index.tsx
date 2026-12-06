/**
 * PROTOTYPE — throwaway.
 *
 * Which variant to draw, and the one extra fetch the books surface needs.
 *
 * That hook is a prototype shortcut with a production follow-up behind it: the
 * collection list says only that a Book has a Reading Status — not when its
 * current Reading started, ended, or what it was rated. Rather than change the
 * API payload to try a layout, the prototype fetches the Reading Log and joins in
 * the component. If a layout wins, the fields it needs belong on `/api/books`.
 *
 * The Readings surface needs no join: the reader judged a Book's category noise
 * beside a Reading, so no reading entry carries one.
 */
import React from 'react';
import './prototype.css';
import type { Book, Reading } from '../../types';
import { getHistory } from '../../services/api';
import { useResource } from '../../hooks/useResource';
import type { BookVariantKey, ReadingVariantKey } from './variants';
import { StripBooks } from './VariantCornerStrip';
import { DateCardReadings } from './VariantDateCards';
import { LabelCardReadings } from './VariantLabelCards';
import { LanesBooks, RiverReadings } from './VariantLanesRiver';
import { LedgerReadings } from './VariantLedger';
import { RegisterReadings } from './VariantRegister';
import { ShelfBooks } from './VariantShelf';
import { PrototypeSwitcher } from './PrototypeSwitcher';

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
}> = ({ variant, history }) => {
    switch (variant) {
        case 'A':
            return <LedgerReadings history={history} />;
        case 'B':
            return <RiverReadings history={history} />;
        case 'D':
            return <RegisterReadings history={history} />;
        case 'E':
            return <DateCardReadings history={history} />;
        case 'F':
            return <LabelCardReadings history={history} />;
    }
};

export { PrototypeSwitcher };
export { useBookVariant, useReadingVariant } from './usePrototypeVariant';
export type { BookVariantKey, ReadingVariantKey } from './variants';
