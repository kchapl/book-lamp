/**
 * The verdict slot and the duration badge.
 *
 * Issue #433: a Reading's outcome is stars or a badge, and it sits in the same
 * place on every surface, so a shelf can be read at a glance. Both surfaces here
 * draw that slot from this module rather than each spelling the rules out again.
 */
import React from 'react';
import { statusClass } from '../utils/status';
import { durationDays, durationLabel } from '../utils/readings';

/** The status a Reading carries while it is under way. */
const OPEN_STATUS = 'In Progress';

/**
 * How a Reading turned out: stars for a finished Book that was rated, the
 * Abandoned badge for a stopped one, and the status badge while it is open.
 */
export const Outcome: React.FC<{ status?: string; rating?: number }> = ({ status, rating }) => {
    if (status === 'Completed') {
        if (rating) {
            return (
                <span className="reading-stars" aria-label={`${rating} out of 5 stars`}>
                    <span aria-hidden="true">
                        {'★'.repeat(rating)}
                        {'☆'.repeat(Math.max(0, 5 - rating))}
                    </span>
                </span>
            );
        }
        // A finished Reading with no score is not reachable through the app: the
        // detail page rates a Reading as it is completed (see book_lamp/utils/
        // readings.py). The word is only a fallback for data that predates that.
        return <span className="reading-outcome-plain">Finished</span>;
    }

    if (status === 'Abandoned') {
        // The badge speaks the app's status, like the open one does. "Stopped"
        // stays in the prose: "Stopped 16 Jan 2024".
        return (
            <span className={`status-badge ${statusClass(status)} reading-outcome`}>Abandoned</span>
        );
    }

    if (status === OPEN_STATUS) {
        return (
            <span className={`status-badge ${statusClass(status)} reading-outcome`}>
                In Progress
            </span>
        );
    }

    return null;
};

/**
 * How long a Reading took — issue #433's "time between start and either stopped
 * or finished". An open Reading reads as "so far", and draws a dashed ring so it
 * is not mistaken for a finished span.
 */
export const DurationBadge: React.FC<{
    start?: string | null;
    end?: string | null;
    open?: boolean;
}> = ({ start, end, open = false }) => {
    const days = durationDays(start, end);
    if (days === null) return null;
    return (
        <span className={`duration-badge${open ? ' is-open' : ''}`}>
            {durationLabel(days)}
            {open ? ' so far' : ''}
        </span>
    );
};
