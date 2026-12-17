import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Layout from '../Layout';
import { AppContext } from '../../App';
import { fetchCovers, getJobStatus } from '../../services/api';
import { CollectionRevisionProvider, useCollectionRevision } from '../../hooks/useCollectionRevision';

vi.mock('../../services/api', () => ({
    fetchCovers: vi.fn(),
    getJobStatus: vi.fn(),
}));

const locationAssign = vi.fn();

beforeEach(() => {
    locationAssign.mockReset();
    vi.stubGlobal('location', { ...window.location, assign: locationAssign });
});

afterEach(() => {
    vi.unstubAllGlobals();
});

describe('Layout navigation', () => {
    const renderLayout = (path = '/') =>
        render(
            <MemoryRouter initialEntries={[path]}>
                <AppContext.Provider
                    value={{
                        theme: 'system',
                        setTheme: vi.fn(),
                        isAuthorized: true,
                        setIsAuthorized: vi.fn(),
                        googleClientId: null,
                        syncStatus: 'ok',
                        logoutUser: vi.fn(),
                    }}
                >
                    <Layout><div>Page content</div></Layout>
                </AppContext.Provider>
            </MemoryRouter>
        );

    it('keeps adding a Book out of the primary navigation', () => {
        const { container } = renderLayout();

        expect(
            container.querySelector('nav[aria-label="Primary"] a[href="/books/new"]')
        ).not.toBeInTheDocument();
        expect(screen.queryByText(/^add book$/i)).not.toBeInTheDocument();
    });

    it('shows the navigation items in the agreed order with their labels and paths', () => {
        const { container } = renderLayout();

        const links = [...container.querySelectorAll('nav[aria-label="Primary"] .nav-links a')];

        expect(links.map((link) => link.textContent?.trim())).toEqual([
            'Home',
            'Reading Log',
            'Reading History',
            'Reading List',
            'Dashboard',
        ]);
        expect(links.map((link) => link.getAttribute('href'))).toEqual([
            '/',
            '/books',
            '/history',
            '/reading-list',
            '/dashboard',
        ]);
    });

    it('shows the same order and labels in the mobile menu', () => {
        const { container } = renderLayout();

        fireEvent.click(container.querySelector('.mobile-menu-toggle') as HTMLElement);

        const links = [...container.querySelectorAll('nav[aria-label="Primary"] .nav-links.nav-open a')];
        expect(links.map((link) => link.textContent?.trim())).toEqual([
            'Home',
            'Reading Log',
            'Reading History',
            'Reading List',
            'Dashboard',
        ]);
    });

    it('marks Reading Log current on the Add Book page, which has no entry of its own', () => {
        const { container } = renderLayout('/books/new');

        const current = container.querySelectorAll('nav[aria-label="Primary"] a[aria-current="page"]');

        expect(current).toHaveLength(1);
        expect(current[0]).toHaveAttribute('href', '/books');
    });
});

describe('Layout account menu', () => {
    const RevisionProbe: React.FC = () => <p>{`revision:${useCollectionRevision()}`}</p>;

    const renderLayout = (isAuthorized = true) => {
        const logoutUser = vi.fn();
        const utils = render(
            <MemoryRouter>
                <CollectionRevisionProvider>
                    <AppContext.Provider
                        value={{
                            theme: 'system',
                            setTheme: vi.fn(),
                            isAuthorized,
                            setIsAuthorized: vi.fn(),
                            googleClientId: null,
                            syncStatus: 'ok',
                            logoutUser,
                        }}
                    >
                        <Layout><div>Page content</div><RevisionProbe /></Layout>
                    </AppContext.Provider>
                </CollectionRevisionProvider>
            </MemoryRouter>
        );
        return { ...utils, logoutUser };
    };

    const trigger = (container: HTMLElement) =>
        container.querySelector('md-text-button[aria-label="Account"]') as HTMLElement | null;
    const exportItem = (container: HTMLElement) =>
        container.querySelector('md-text-button[aria-label="Export my data as CSV"]') as HTMLElement | null;
    const coversItem = (container: HTMLElement) =>
        container.querySelector('md-text-button[aria-label="Fill in missing book covers"]') as HTMLElement | null;
    const signOutItem = (container: HTMLElement) =>
        container.querySelector('md-text-button[aria-label="Sign out"]') as HTMLElement | null;

    const openMenu = (container: HTMLElement) => {
        fireEvent.click(trigger(container) as HTMLElement);
    };

    it('keeps the export out of the nav until the account menu is open', () => {
        const { container } = renderLayout();

        expect(exportItem(container)).not.toBeInTheDocument();

        openMenu(container);

        expect(exportItem(container)).toBeInTheDocument();
    });

    it('downloads the CSV from the account menu', () => {
        const { container } = renderLayout();
        openMenu(container);

        fireEvent.click(exportItem(container) as HTMLElement);

        expect(locationAssign).toHaveBeenCalledWith('/api/export/csv');
    });

    it('starts the missing-covers run from the account menu and shows its report', async () => {
        vi.mocked(fetchCovers).mockResolvedValue({ job_id: 'cover-job' });
        vi.mocked(getJobStatus).mockResolvedValue({
            id: 'cover-job',
            status: 'completed',
            progress: 100,
            result: 'Checked 2 book(s) without a cover: filled 1, replaced 0 placeholders, 1 still missing.',
        });

        const { container } = renderLayout();
        openMenu(container);

        fireEvent.click(coversItem(container) as HTMLElement);

        expect(fetchCovers).toHaveBeenCalledWith([]);
        expect(
            await screen.findByText(
                'Checked 2 book(s) without a cover: filled 1, replaced 0 placeholders, 1 still missing.'
            )
        ).toBeInTheDocument();
    });

    it('refetches the collection when the run that filled covers finishes', async () => {
        vi.mocked(fetchCovers).mockResolvedValue({ job_id: 'cover-job' });
        vi.mocked(getJobStatus).mockResolvedValue({
            id: 'cover-job',
            status: 'completed',
            progress: 100,
            result: 'Checked 1 book(s) without a cover: filled 1, replaced 0 placeholders, 0 still missing.',
        });

        const { container } = renderLayout();
        expect(screen.getByText('revision:0')).toBeInTheDocument();

        openMenu(container);
        fireEvent.click(coversItem(container) as HTMLElement);

        expect(await screen.findByText('revision:1')).toBeInTheDocument();
    });

    it('does not refetch the collection when the run fails', async () => {
        vi.mocked(fetchCovers).mockResolvedValue({ job_id: 'cover-job' });
        vi.mocked(getJobStatus).mockResolvedValue({
            id: 'cover-job',
            status: 'failed',
            progress: 0,
            error: 'No provider answered',
        });

        const { container } = renderLayout();
        openMenu(container);
        fireEvent.click(coversItem(container) as HTMLElement);

        expect(await screen.findByText('No provider answered')).toBeInTheDocument();
        expect(screen.getByText('revision:0')).toBeInTheDocument();
    });

    it('keeps the cover utility out of the nav until the account menu is open', () => {
        const { container } = renderLayout();

        expect(coversItem(container)).not.toBeInTheDocument();

        openMenu(container);

        expect(coversItem(container)).toBeInTheDocument();
    });

    it('signs out from the account menu', () => {
        const { container, logoutUser } = renderLayout();
        openMenu(container);

        fireEvent.click(signOutItem(container) as HTMLElement);

        expect(logoutUser).toHaveBeenCalledTimes(1);
    });

    it('reports whether the menu is open on its trigger', () => {
        const { container } = renderLayout();

        expect(trigger(container)).toHaveAttribute('aria-haspopup', 'menu');
        expect(trigger(container)).toHaveAttribute('aria-expanded', 'false');

        openMenu(container);

        expect(trigger(container)).toHaveAttribute('aria-expanded', 'true');
    });

    it('closes the account menu on Escape', () => {
        const { container } = renderLayout();
        openMenu(container);

        fireEvent.keyDown(document, { key: 'Escape' });

        expect(exportItem(container)).not.toBeInTheDocument();
        expect(trigger(container)).toHaveAttribute('aria-expanded', 'false');
    });

    it('closes the account menu when the reader clicks elsewhere', () => {
        const { container } = renderLayout();
        openMenu(container);

        fireEvent.mouseDown(document.body);

        expect(exportItem(container)).not.toBeInTheDocument();
    });

    it('offers signed-out visitors no account menu, export or sign out', () => {
        const { container } = renderLayout(false);

        expect(trigger(container)).not.toBeInTheDocument();
        expect(exportItem(container)).not.toBeInTheDocument();
        expect(signOutItem(container)).not.toBeInTheDocument();
    });
});
