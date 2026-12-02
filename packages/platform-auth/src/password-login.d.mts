export const AUTH_KEY_EXPIRED: "AUTH_KEY_EXPIRED";

export function extractLoginPublicKey(payload: unknown): string | null;

export function passwordLoginBody(
  loginCode: string,
  password: string,
  domainId: string | undefined,
  encrypt: (value: string) => string | false,
): { loginCode: string; password: string; domainId: string | undefined } | null;
