// An invite token waits here while its person signs in: the trip through /login (and GitHub)
// would lose the link's `#` part. sessionStorage ends with the tab, so a token isn't kept.
const KEY = "dbsay.invite";

export function keepInvite(token: string): void {
  window.sessionStorage.setItem(KEY, token);
}

export function keptInvite(): string | null {
  return window.sessionStorage.getItem(KEY);
}

export function forgetInvite(): void {
  window.sessionStorage.removeItem(KEY);
}
