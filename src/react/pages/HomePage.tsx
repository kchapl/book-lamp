import React, { useContext } from 'react';
import { AppContext } from '../App';
import GoogleAuth from '../components/GoogleAuth';
import RecommendationCard from '../components/RecommendationCard';
import { Button } from '../ui';
import { getRecommendations } from '../services/api';
import { useResource } from '../hooks/useResource';
import type { RecommendationState } from '../types';

/** What to say when the list is empty, which is not the same as nothing to say. */
const EMPTY_STATES: Record<Exclude<RecommendationState, 'ok'>, string> = {
    not_configured:
        'Recommendations are switched off: set LLM_API_KEY to have books suggested from what you rated.',
    no_liked_books:
        'Recommendations need a few Completed Readings rated 5 stars before there is anything to go on.',
    all_known: 'Every book suggested is already in your collection.',
    failed: 'Books could not be suggested this time. Try again later.',
};

const HomePage: React.FC = () => {
    const { isAuthorized } = useContext(AppContext);

    const loadRecommendations = async () => getRecommendations();

    // Recommendations need a session, so the resource stays disabled — and not
    // loading — until the visitor is signed in.
    const { data, loading, error } = useResource(loadRecommendations, [isAuthorized], {
        enabled: isAuthorized,
        errorMessage: 'Failed to load recommendations',
    });

    const recommendations = data?.recommendations ?? [];
    const emptyMessage = data && data.state !== 'ok' ? EMPTY_STATES[data.state] : null;

    return (
        <div className="home-page page">
            <section className="hero">
                <p className="eyebrow label-placard">Reading history</p>
                <h1>Your books.</h1>
                {isAuthorized ? (
                    <div className="hero-actions">
                        <Button variant="filled" icon="books" to="/books">
                            Browse your books
                        </Button>
                        <Button variant="outlined" icon="chart" to="/dashboard">
                            Open the dashboard
                        </Button>
                    </div>
                ) : (
                    <div className="auth-card">
                        <p>Sign in with Google to open your reading history:</p>
                        <GoogleAuth />
                    </div>
                )}
            </section>

            {loading ? (
                <section className="recommendations" aria-busy="true">
                    <h2>Recommended for you</h2>
                    {/* The refresh can take a few seconds; saying what it is
                        doing is the difference between working and hung. */}
                    <p className="recommendations-note" role="status">
                        Looking for books you might like…
                    </p>
                    <div className="skeleton-grid">
                        {[1, 2, 3].map((i) => (
                            <div key={i} className="skeleton-card">
                                <div className="skeleton-image" />
                                <div className="skeleton-title" />
                                <div className="skeleton-author" />
                            </div>
                        ))}
                    </div>
                </section>
            ) : recommendations.length > 0 ? (
                <section className="recommendations">
                    <h2>Recommended for you</h2>
                    <div className="recommendation-grid">
                        {recommendations.map((recommendation) => (
                            <RecommendationCard key={recommendation.id} recommendation={recommendation} />
                        ))}
                    </div>
                </section>
            ) : error ? (
                <p className="error-message">{error}</p>
            ) : emptyMessage ? (
                <section className="recommendations">
                    <h2>Recommended for you</h2>
                    <p className="recommendations-note">{emptyMessage}</p>
                </section>
            ) : null}
        </div>
    );
};

export default HomePage;
