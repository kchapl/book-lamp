/**
 * PROTOTYPE — throwaway. The small pieces every variant needs: a cover, the
 * outcome slot (issue #433: stars and the abandoned badge live in the same
 * place), the duration badge and the category badge.
 */
import React from 'react';
import type { Book } from '../../types';
import { durationDays, durationLabel } from './labels';

/** A Book's cover at a chosen size, or the shelf's placeholder. */
export const Cover: React.FC<{ book: Partial<Book>; size?: 'sm' | 'md' | 'lg' }> = ({
    book,
    size = 'md',
}) => {
    const src = book.cover_url || book.thumbnail_url;
    return (
        <span className={`pt-cover pt-cover-${size}`}>
            {src ? <img src={src} alt="" loading="lazy" /> : <span aria-hidden="true">📖</span>}
        </span>
    );
};

/**
 * The one slot that says how a Reading turned out: stars for a finished book
 * that was rated, the abandoned badge for a stopped one, and a quiet "reading"
 * marker while it is open. Same place, same height, in every view.
 */
export const Outcome: React.FC<{ status?: string; rating?: number; showWord?: boolean }> = ({
    status,
    rating,
    showWord = false,
}) => {
    if (status === 'Abandoned') {
        return (
            <span className="status-badge status-abandoned pt-outcome">
                {showWord ? 'Stopped' : 'Abandoned'}
            </span>
        );
    }

    if (status === 'Completed') {
        if (rating) {
            return (
                <span className="pt-stars" aria-label={`${rating} out of 5 stars`}>
                    <span aria-hidden="true">
                        {'★'.repeat(rating)}
                        {'☆'.repeat(Math.max(0, 5 - rating))}
                    </span>
                </span>
            );
        }
        // A finished Reading does not always carry a score. Saying so is the
        // difference between "this slot has no stars" and "something went wrong".
        return (
            <span className="pt-outcome pt-outcome-plain">
                {showWord && <>Finished<span className="pt-outcome-sep">·</span></>}
                <span className="pt-unrated">unrated</span>
            </span>
        );
    }

    return <span className="status-badge status-in-progress pt-outcome">Reading</span>;
};

/** Issue #433's "time between start and either stopped or finished". */
export const DurationBadge: React.FC<{
    start?: string;
    end?: string;
    open?: boolean;
    /** Prefix the closed form with "in", the open form with "for". */
    prose?: boolean;
}> = ({ start, end, open, prose = false }) => {
    const days = durationDays(start, end);
    if (days === null) return null;
    return (
        <span className={`pt-duration${open ? ' is-open' : ''}`}>
            {prose ? (open ? 'for ' : 'in ') : null}
            {durationLabel(days)}
            {open ? ' so far' : ''}
        </span>
    );
};

/** Issue #433's category badge. */
export const CategoryBadge: React.FC<{ category?: string }> = ({ category }) =>
    category ? <span className="pt-category">{category}</span> : null;

/** The short lead that says what a surface is for, so the pair reads as a pair. */
export const Lead: React.FC<{ children: React.ReactNode }> = ({ children }) => (
    <p className="pt-lead">{children}</p>
);
