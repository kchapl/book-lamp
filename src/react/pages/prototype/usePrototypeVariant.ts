/**
 * PROTOTYPE — throwaway.
 *
 * Two axes, two parameters (`?variant=` for books, `?readings=` for readings), so
 * the two surfaces can be judged independently. Each choice is also kept in
 * session storage under its own key, so following the nav keeps both.
 *
 * Nothing resolves to a variant without the parameter having been asked for at
 * least once in this tab, so a production build never shows the variants or the
 * switcher unbidden.
 */
import { useCallback } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
    BookVariantKey,
    BOOK_VARIANTS,
    ReadingVariantKey,
    READING_VARIANTS,
    VariantAxis,
} from './variants';

const PARAM: Record<VariantAxis, string> = {
    books: 'variant',
    readings: 'readings',
};

const STORAGE_KEY: Record<VariantAxis, string> = {
    books: 'book-lamp-prototype-books',
    readings: 'book-lamp-prototype-readings',
};

function remembered(axis: VariantAxis, allowed: readonly string[]): string | null {
    try {
        const value = window.sessionStorage.getItem(STORAGE_KEY[axis]);
        return value && allowed.includes(value) ? value : null;
    } catch {
        return null;
    }
}

function remember(axis: VariantAxis, value: string | null): void {
    try {
        if (value) {
            window.sessionStorage.setItem(STORAGE_KEY[axis], value);
        } else {
            window.sessionStorage.removeItem(STORAGE_KEY[axis]);
        }
    } catch {
        // Storage can be denied; the URL alone is still enough to switch.
    }
}

function useVariant(axis: VariantAxis, allowed: readonly string[]): string | null {
    const [searchParams] = useSearchParams();
    const fromUrl = searchParams.get(PARAM[axis]);
    if (fromUrl && allowed.includes(fromUrl)) return fromUrl;
    return remembered(axis, allowed);
}

/** The books variant being looked at, or null for the real grid. */
export function useBookVariant(): BookVariantKey | null {
    return useVariant(
        'books',
        BOOK_VARIANTS.map((variant) => variant.key)
    ) as BookVariantKey | null;
}

/** The readings variant being looked at, or null for the real log. */
export function useReadingVariant(): ReadingVariantKey | null {
    return useVariant(
        'readings',
        READING_VARIANTS.map((variant) => variant.key)
    ) as ReadingVariantKey | null;
}

/** Write one axis' variant to the URL (replacing the history entry) and the tab. */
export function useSetPrototypeVariant(axis: VariantAxis): (variant: string) => void {
    const [, setSearchParams] = useSearchParams();

    return useCallback(
        (variant: string) => {
            remember(axis, variant);
            setSearchParams(
                (current) => {
                    const next = new URLSearchParams(current);
                    next.set(PARAM[axis], variant);
                    return next;
                },
                { replace: true }
            );
        },
        [axis, setSearchParams]
    );
}

/** Leave one axis for the real page, keeping every filter that was set. */
export function useExitPrototype(axis: VariantAxis): () => void {
    const [, setSearchParams] = useSearchParams();

    return useCallback(() => {
        remember(axis, null);
        setSearchParams(
            (current) => {
                const next = new URLSearchParams(current);
                next.delete(PARAM[axis]);
                return next;
            },
            { replace: true }
        );
    }, [axis, setSearchParams]);
}
