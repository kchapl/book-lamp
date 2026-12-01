import React from 'react';
import { Link } from 'react-router-dom';
import type { Recommendation } from '../types';

interface RecommendationCardProps {
    recommendation: Recommendation;
}

/**
 * A recommendation stated as itself, not as a Book.
 *
 * It has no readings and usually no page: linking one to `/books/<id>` sent the
 * reader to the recommendation's own row id, which is not a Book. The card
 * therefore links only when the ISBN is already in the collection, and always
 * carries the reason the reader was offered it.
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
