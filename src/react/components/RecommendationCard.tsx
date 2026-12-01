import React from 'react';
import { Link } from 'react-router-dom';
import type { Recommendation } from '../types';

interface RecommendationCardProps {
    recommendation: Recommendation;
}

/**
 * A recommendation stated as itself, not as a Book.
 *
 * A recommendation has no readings and usually no page, so the card links only
 * when the ISBN is already in the collection — `book_id` is the Book's id, and
 * is absent otherwise. The reason the reader was offered it always shows.
 */
const RecommendationCard: React.FC<RecommendationCardProps> = ({ recommendation }) => {
    const { title, author, isbn13, justification, book_id } = recommendation;

    const placard = (
        <>
            <h3 className="recommendation-title">{title}</h3>
            <p className="recommendation-author">{author}</p>
            {isbn13 && <p className="recommendation-isbn">ISBN {isbn13}</p>}
            <p className="recommendation-reason">{justification}</p>
            {book_id ? <p className="recommendation-in-collection">Already in your collection</p> : null}
        </>
    );

    return book_id ? (
        <Link to={`/books/${book_id}`} className="recommendation-card">
            {placard}
        </Link>
    ) : (
        <article className="recommendation-card">{placard}</article>
    );
};

export default RecommendationCard;
