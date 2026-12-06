/**
 * PROTOTYPE — throwaway. The floating bar that flips between the options for the
 * surface it is on.
 *
 * Deliberately styled off the design language (inverse surface, pill, elevation
 * 3) so it reads as a tool sitting on top of the page, not as part of it.
 */
import React, { useEffect } from 'react';
import { VariantAxis, variantsFor } from './variants';
import { useExitPrototype, useSetPrototypeVariant } from './usePrototypeVariant';

interface PrototypeSwitcherProps {
    axis: VariantAxis;
    current: string;
}

export const PrototypeSwitcher: React.FC<PrototypeSwitcherProps> = ({ axis, current }) => {
    const setVariant = useSetPrototypeVariant(axis);
    const exit = useExitPrototype(axis);
    const options = variantsFor(axis);

    const index = Math.max(
        0,
        options.findIndex((entry) => entry.key === current)
    );
    const option = options[index];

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
            setVariant(options[(index + step + options.length) % options.length].key);
        };

        window.addEventListener('keydown', onKeyDown);
        return () => window.removeEventListener('keydown', onKeyDown);
    }, [index, options, setVariant]);

    return (
        <div className="pt-switcher" role="group" aria-label={`Prototype variant for ${axis}`}>
            <span className="pt-switcher-tag">Prototype · {axis}</span>

            <button
                type="button"
                className="pt-switcher-step"
                onClick={() => setVariant(options[(index - 1 + options.length) % options.length].key)}
                aria-label="Previous variant"
            >
                ‹
            </button>

            <span className="pt-switcher-label" aria-live="polite">
                {option.key} · {option.label}
            </span>

            <button
                type="button"
                className="pt-switcher-step"
                onClick={() => setVariant(options[(index + 1) % options.length].key)}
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
