/**
 * The rules that say a Reading's dates, its length and its outcome.
 *
 * Both surfaces read the wording from here, so these are assertions about the
 * wording itself rather than about either page.
 */
import { describe, expect, it } from 'vitest';
import {
    anchorDate,
    dayMonthYear,
    durationDays,
    durationLabel,
    groupedBy,
    monthYear,
    outcomeSentence,
    outcomeWord,
    readingCountLabel,
} from '../readings';

describe('dayMonthYear', () => {
    it('writes the day first, whatever the machine locale is', () => {
        expect(dayMonthYear('2024-03-20')).toBe('20 Mar 2024');
    });

    it('leaves a missing or unparseable date alone', () => {
        expect(dayMonthYear(undefined)).toBe('');
        expect(dayMonthYear('not a date')).toBe('not a date');
    });
});

describe('monthYear', () => {
    it('names the month in full', () => {
        expect(monthYear('2024-03-20')).toBe('March 2024');
    });
});

describe('anchorDate', () => {
    it('files an ended Reading under its end and an open one under its start', () => {
        expect(anchorDate({ start_date: '2024-01-01', end_date: '2024-02-01' })).toBe('2024-02-01');
        expect(anchorDate({ start_date: '2024-01-01' })).toBe('2024-01-01');
    });
});

describe('durationDays', () => {
    it('counts both ends of a finished Reading', () => {
        expect(durationDays('2024-03-01', '2024-03-20')).toBe(20);
    });

    it('measures an open Reading against the given day', () => {
        expect(durationDays('2024-03-01', null, new Date('2024-03-10T00:00:00'))).toBe(10);
    });

    it('does not add a day to an open Reading because the hour is late', () => {
        expect(durationDays('2024-03-10', null, new Date('2024-03-10T23:30:00'))).toBe(1);
        expect(durationDays('2024-03-01', null, new Date('2024-03-10T23:30:00'))).toBe(10);
    });

    it('has nothing to say without a start date', () => {
        expect(durationDays(undefined, '2024-03-20')).toBeNull();
    });

    it('refuses an end that precedes its start', () => {
        expect(durationDays('2024-03-20', '2024-03-01')).toBeNull();
    });
});

describe('durationLabel', () => {
    it('says a single day in the singular', () => {
        expect(durationLabel(1)).toBe('1 day');
        expect(durationLabel(20)).toBe('20 days');
    });
});

describe('outcome', () => {
    it('names the finished and the stopped Reading', () => {
        expect(outcomeWord('Completed')).toBe('Finished');
        expect(outcomeWord('Abandoned')).toBe('Stopped');
        expect(outcomeWord('In Progress')).toBe('Reading');
    });

    it('says when it ended, or since when it has been running', () => {
        expect(
            outcomeSentence({ status: 'Completed', start_date: '2024-03-01', end_date: '2024-03-20' })
        ).toBe('Finished 20 Mar 2024');
        expect(
            outcomeSentence({ status: 'Abandoned', start_date: '2024-01-01', end_date: '2024-01-16' })
        ).toBe('Stopped 16 Jan 2024');
        expect(outcomeSentence({ status: 'In Progress', start_date: '2024-05-01' })).toBe(
            'Reading since 1 May 2024'
        );
        expect(outcomeSentence(null)).toBeNull();
    });
});

describe('readingCountLabel', () => {
    it('speaks up only when a Book holds more than one Reading', () => {
        expect(readingCountLabel(1)).toBeNull();
        expect(readingCountLabel(2)).toBe('2 readings');
    });
});

describe('groupedBy', () => {
    it('groups runs of the same key, keeping the order it was given', () => {
        const groups = groupedBy(
            [
                { month: 'March 2024', id: 1 },
                { month: 'March 2024', id: 2 },
                { month: 'April 2024', id: 3 },
            ],
            (item) => item.month
        );

        expect(groups.map((group) => [group.key, group.items.map((item) => item.id)])).toEqual([
            ['March 2024', [1, 2]],
            ['April 2024', [3]],
        ]);
    });
});
