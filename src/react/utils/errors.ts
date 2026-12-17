/** The API's reason for a 400 refusal, or the caller's friendly fallback. */
export function refusalMessage(err: unknown, fallback: string): string {
    if (err instanceof Error) {
        const refusal = /^HTTP 400:\s*(.+)$/.exec(err.message);
        if (refusal) return refusal[1];
    }
    return fallback;
}
