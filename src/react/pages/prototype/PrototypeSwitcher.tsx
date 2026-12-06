/**
 * PROTOTYPE — throwaway. The floating bar that flips between variants.
 *
 * Deliberately styled off the design language (inverse surface, pill, elevation
 * 3) so it reads as a tool sitting on top of the page, not as part of it.
 */
import React, { useEffect } from 'react';
import { PROTOTYPE_VARIANTS, VariantKey } from './variants';
import { useExitPrototype, useSetPrototypeVariant } from './usePrototypeVariant';

export const PrototypeSwitcher: React.FC<{ variant: VariantKey }> = ({ variant }) => {
    const setVariant = useSetPrototypeVariant();
    const exit = useExitPrototype();

    const index = PROTOTYPE_VARIANTS.findIndex((entry) => entry.key === variant);
    const current = PROTOTYPE_VARIANTS[index];

    useEffect(() => {
        const onKeyDown = (event: KeyboardEvent) => {
            if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;

            // Arrows belong to the field while one has focus.
            const target = event.target as HTMLElement | null;
            if (target?.closest('input, textarea, select, [contenteditable="true"], md-outlined-text-field')) {
                return;
            }

            event.preventDefault();
            const step = event.key === 'ArrowLeft' ? -1 : 1;
            const next = PROTOTYPE_VARIANTS[(index + step + PROTOTYPE_VARIANTS.length) % PROTOTYPE_VARIANTS.length];
            setVariant(next.key);
        };

        window.addEventListener('keydown', onKeyDown);
        return () => window.removeEventListener('keydown', onKeyDown);
    }, [index, setVariant]);

    return (
        <div className="pt-switcher" role="group" aria-label="Prototype variant">
            <span className="pt-switcher-tag">Prototype</span>

            <button
                type="button"
                className="pt-switcher-step"
                onClick={() => setVariant(PROTOTYPE_VARIANTS[(index - 1 + PROTOTYPE_VARIANTS.length) % PROTOTYPE_VARIANTS.length].key)}
                aria-label="Previous variant"
            >
                ‹
            </button>

            <span className="pt-switcher-label" aria-live="polite">
                {current.key} · {current.label}
            </span>

            <button
                type="button"
                className="pt-switcher-step"
                onClick={() => setVariant(PROTOTYPE_VARIANTS[(index + 1) % PROTOTYPE_VARIANTS.length].key)}
                aria-label="Next variant"
            >
                ›
            </button>

            <button type="button" className="pt-switcher-exit" onClick={exit} aria-label="Leave the prototype">
                ✕
            </button>
        </div>
    );
};
