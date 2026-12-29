const REPOSITORY = "https://github.com/ombade/Saydb";

export const LINKS = {
  github: REPOSITORY,
  docs: `${REPOSITORY}/tree/main/docs/site`,
  quickstart: `${REPOSITORY}/blob/main/docs/site/quickstart.md`,
  security: `${REPOSITORY}/blob/main/SECURITY.md`,
  licence: `${REPOSITORY}/blob/main/LICENSE`,
} as const;

/** The API redirects to GitHub and back, then sets the cookie, so this is a full page load. */
export const SIGN_IN = "/api/v1/auth/github/start";
