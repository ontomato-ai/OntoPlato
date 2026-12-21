export const AUTH_KEY_EXPIRED: "AUTH_KEY_EXPIRED";

export function extractLoginPublicKey(payload: unknown): string | null;
export function extractLoginChallenge(payload: unknown): string | null;
export function challengeLoginBody(
  publicKey: string, challenge: string, loginCode: string, password: string, domainId?: string, newPassword?: string,
): Promise<{ envelope: { wrappedKey: string; iv: string; contents: string } }>;

export function passwordLoginBody(
  loginCode: string,
  password: string,
  domainId: string | undefined,
  encrypt: (value: string) => string | false,
): { loginCode: string; password: string; domainId: string | undefined } | null;
