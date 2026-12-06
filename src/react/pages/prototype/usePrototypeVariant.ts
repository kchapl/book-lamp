/**
 * PROTOTYPE — throwaway.
 *
 * The variant lives in `?variant=` so it is shareable and reload-stable, and a
 * copy is kept in session storage so following the nav from My Books to History
 * keeps the same pair. Nothing resolves to a variant without the query
 * parameter having been asked for at least once in this tab, so a production
 * build never shows the variant pages or the switcher unbidden.
 */
import { useCallback } from 'react';
import { useSearchParams } from 'react-router-dom';
import { isVariantKey, VariantKey } from './variants';

const STORAGE_KEY = 'book-lamp-prototype-variant';

function remembered(): VariantKey | null {
    try {
        const value = window.sessionStorage.getItem(STORAGE_KEY);
        return isVariantKey(value) ? value : null;
    } catch {
        return null;
    }
}

function remember(variant: VariantKey | null): void {
    try {
        if (variant) {
            window.sessionStorage.setItem(STORAGE_KEY, variant);
        } else {
            window.sessionStorage.removeItem(STORAGE_KEY);
        }
    } catch {
        // Storage can be denied; the URL alone is still enough to switch.
    }
}

/** The variant being looked at, or null for the real pages. */
export function usePrototypeVariant(): VariantKey | null {
    const [searchParams] = useSearchParams();
    const fromUrl = searchParams.get('variant');
    return isVariantKey(fromUrl) ? fromUrl : remembered();
}

/** Write the variant to the URL (replacing the history entry) and to the tab. */
export function useSetPrototypeVariant(): (variant: VariantKey) => void {
    const [, setSearchParams] = useSearchParams();

    return useCallback(
        (variant: VariantKey) => {
            remember(variant);
            setSearchParams(
                (current) => {
                    const next = new URLSearchParams(current);
                    next.set('variant', variant);
                    return next;
                },
                { replace: true }
            );
        },
        [setSearchParams]
    );
}

/** Leave the prototype for the real page, keeping every filter that was set. */
export function useExitPrototype(): () => void {
    const [, setSearchParams] = useSearchParams();

    return useCallback(() => {
        remember(null);
        setSearchParams(
            (current) => {
                const next = new URLSearchParams(current);
                next.delete('variant');
                return next;
            },
            { replace: true }
        );
    }, [setSearchParams]);
}
