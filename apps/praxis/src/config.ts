import "dotenv/config";
import { z } from "zod";

const blankToUndefined = (value: unknown) =>
  typeof value === "string" && value.trim() === "" ? undefined : value;
const optionalText = z.preprocess(blankToUndefined, z.string().min(1).optional());
const optionalJson = z.preprocess(blankToUndefined, z.string().optional());

const schema = z.object({
  ONTOPRAXIS_HOST: z.string().min(1).default("127.0.0.1"),
  PORT: z.coerce.number().int().positive().default(18600),
  DATABASE_URL: z.string().min(1),
  ONTOMATO_BASE_URL: z.string().url().default("http://127.0.0.1:8080"),
  /** Compatibility mode for the 5.0 single-domain deployment. */
  ONTOMATO_DOMAIN_ID: optionalText,
  ONTOMATO_LOGIN_CODE: z.preprocess(
    blankToUndefined,
    z.string().min(1).default("test"),
  ),
  ONTOMATO_PASSWORD: z.preprocess(
    blankToUndefined,
    z.string().min(1).default("admin"),
  ),
  /**
   * Fallback when an Action carries no approvalMode. Existing installations have no such field,
   * so the safe default is human; a sandbox domain may set auto.
   */
  ONTOMATO_ACTION_DEFAULT_APPROVAL: z.enum(["auto", "human"]).default("human"),
  ONTOMATO_AUTH_PUBLIC_KEY: optionalText,
  /** Shared HMAC key for the short-lived Case execution assertion sent to data-engine. */
  ONTOMATO_CASE_SIGNING_KEY: optionalText,
  /**
   * Per-principal credentials, as JSON: {"rnd1":{"loginCode":"rnd1","password":"..."}}.
   * A step executes as its executor; without an entry the step fails instead of silently
   * borrowing the service account.
   */
  ONTOMATO_PRINCIPAL_CREDENTIALS: optionalJson,
  /** "deny" (default) refuses an unmapped principal; "service" is an explicit opt-in. */
  ONTOMATO_EXECUTOR_FALLBACK: z.enum(["deny", "service"]).default("deny"),
  /**
   * Whether a mutating call must present the caller's platform token.
   *
   * <p>On by default: without it, `decider`, `assignedBy` and `requester` are claims the server cannot check, so an
   * authorization rule is only advisory. Turn it off only for a sandbox where every caller is already trusted.</p>
   */
  ONTOPRAXIS_REQUIRE_CREDENTIAL: z
    .enum(["true", "false"])
    .default("true")
    .transform((value) => value === "true"),
  /**
   * The single subject this deployment runs as, when its edition publishes no account directory.
   *
   * Unset means "do not invent a name": an unassignable pool step then stays a pool and the
   * eligibility check allows it because there is no directory to contradict. Set it (for example
   * to `admin` on an open-source install) to make that fallback explicit in the ledger instead.
   */
  ONTOPRAXIS_SINGLE_SUBJECT: optionalText,
  /** How long a domain's subject/role directory may be reused before it is re-read. */
  ONTOPRAXIS_DIRECTORY_TTL_MS: z.coerce.number().int().nonnegative().default(5000),
  ONTOPRAXIS_SYSTEM_PRINCIPAL: z.preprocess(
    blankToUndefined,
    z.string().min(1).default("ontopraxis-system"),
  ),
  /** Legacy defaults used when a domain entry does not declare its own reader credentials. */
  ONTOPRAXIS_READER_ROLE: optionalText,
  ONTOPRAXIS_READER_PASSWORD: optionalText,
  /** Token used only by the internal domain provisioning API. Unset disables provisioning. */
  ONTOPRAXIS_ADMIN_TOKEN: optionalText,
  /** Master key for credentials stored in control.praxis_domain. */
  ONTOPRAXIS_SECRET_KEY: z.preprocess(
    blankToUndefined,
    z.string().min(16).optional(),
  ),
  /** How often a running process reconciles its domain runtimes with the system table. */
  ONTOPRAXIS_DOMAIN_REFRESH_MS: z.coerce
    .number()
    .int()
    .positive()
    .default(3000),
});

export type Config = z.infer<typeof schema>;

export interface DomainConfig {
  domainId: string;
  loginCode: string;
  password: string;
  principalCredentials?: string;
  executorFallback: "deny" | "service";
  singleSubject: string | null;
  readerRole: string | null;
  readerPassword: string | null;
}

export function loadConfig(env: NodeJS.ProcessEnv = process.env): Config {
  return schema.parse(env);
}

/**
 * Resolve the legacy 5.0 single-domain environment.
 *
 * New deployments store domain configuration in control.praxis_domain. This environment path
 * remains only so a 5.0 deployment can roll forward before its domain is imported.
 */
export function loadLegacyDomainConfig(config: Config): DomainConfig | null {
  if (!config.ONTOMATO_DOMAIN_ID) return null;
  return {
    domainId: config.ONTOMATO_DOMAIN_ID,
    loginCode: config.ONTOMATO_LOGIN_CODE,
    password: config.ONTOMATO_PASSWORD,
    principalCredentials: config.ONTOMATO_PRINCIPAL_CREDENTIALS,
    executorFallback: config.ONTOMATO_EXECUTOR_FALLBACK,
    singleSubject: config.ONTOPRAXIS_SINGLE_SUBJECT ?? null,
    readerRole: config.ONTOPRAXIS_READER_ROLE ?? null,
    readerPassword: config.ONTOPRAXIS_READER_PASSWORD ?? null,
  };
}
