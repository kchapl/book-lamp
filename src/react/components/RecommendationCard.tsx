import React, { useState } from 'react';
import { createBook, lookupISBN } from '../services/api';
import { useRefreshCollection } from '../hooks/useCollectionRevision';
import { Button } from '../ui';
import type { Recommendation } from '../types';

interface RecommendationCardProps {
    recommendation: Recommendation;
}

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
            // The ISBN names the edition, so its record is the Book: it carries
            // the cover, publisher, year and subjects the suggestion does not.
            const record = await lookupISBN(isbn13);
            await createBook(record ? { ...record, id: undefined, isbn: isbn13 } : { isbn: isbn13 });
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
