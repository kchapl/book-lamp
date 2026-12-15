import React, { useState } from 'react';
import { createBook, lookupISBN } from '../services/api';
import { useRefreshCollection } from '../hooks/useCollectionRevision';
import { Button } from '../ui';
import type { Recommendation } from '../types';

interface RecommendationCardProps {
    recommendation: Recommendation;
}

/**
 * Whether a provider's title names a book the suggestion clearly does not.
 *
 * A guard, not the work-comparison rule the API owns: it refuses only when the
 * two titles share no word at all, so a subtitle, an article or a spelling
 * difference never blocks a valid add.
 */
const clearlyAnotherBook = (recordTitle: string, suggestedTitle: string): boolean => {
    const words = (title: string) =>
        new Set(
            title
                .toLowerCase()
                .split(/[^a-z0-9]+/)
                .filter((word) => word.length > 2)
        );
    const suggested = words(suggestedTitle);
    return ![...words(recordTitle)].some((word) => suggested.has(word));
};

/**
 * A recommendation stated as itself, not as a Book.
 *
 * A recommendation is a Book the reader does not have, so it has no page to
 * open. Adding it is what turns it into one: the create path queues the Book,
 * which is how the reader says they mean to read it.
 */
const RecommendationCard: React.FC<RecommendationCardProps> = ({ recommendation }) => {
    const { title, author, isbn13, justification } = recommendation;
    const [adding, setAdding] = useState(false);
    const [added, setAdded] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const refreshCollection = useRefreshCollection();

    const handleAdd = async () => {
        setAdding(true);
        setError(null);
        try {
            // The ISBN names the edition, so its record is the Book: the model's
            // title is only a suggestion, and a record that names a different
            // work means the ISBN is not this Book's. The record also carries
            // the cover, publisher, year and subjects the suggestion does not,
            // so the Book is created whole rather than as a bare title.
            const record = await lookupISBN(isbn13);
            if (!record) {
                throw new Error(`no record for ISBN ${isbn13}`);
            }
            if (clearlyAnotherBook(record.title, title)) {
                setError(`ISBN ${isbn13} belongs to a different book, so “${title}” was not added.`);
                return;
            }
            await createBook({ ...record, id: undefined, isbn: isbn13 });
            setAdded(true);
            refreshCollection();
        } catch (err) {
            console.error('Failed to add recommended book to reading list:', err);
            setError(`Could not add “${title}” to your Reading List. Please try again.`);
        } finally {
            setAdding(false);
        }
    };

    return (
        <article className="recommendation-card">
            <h3 className="recommendation-title">{title}</h3>
            <p className="recommendation-author">{author}</p>
            {isbn13 && <p className="recommendation-isbn">ISBN {isbn13}</p>}
            <p className="recommendation-reason">{justification}</p>
            {isbn13 ? (
                added ? (
                    <p className="recommendation-added" role="status">
                        Added to your reading list.
                    </p>
                ) : (
                    <Button
                        variant="filled"
                        icon="plus"
                        className="recommendation-add"
                        onClick={handleAdd}
                        disabled={adding}
                    >
                        {adding ? 'Adding…' : 'Add to Reading List'}
                    </Button>
                )
            ) : (
                <p className="recommendation-unavailable">
                    No ISBN, so it cannot be added automatically.
                </p>
            )}
            {error && (
                <p className="error-message" role="alert">
                    {error}
                </p>
            )}
        </article>
    );
};

export default RecommendationCard;
