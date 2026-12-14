import "dotenv/config";
import { z } from "zod";

const blankToUndefined = (value: unknown) =>
  typeof value === "string" && value.trim() === "" ? undefined : value;
const optionalText = z.preprocess(blankToUndefined, z.string().min(1).optional());
const optionalUrl = z.preprocess(blankToUndefined, z.string().url().optional());

const schema = z.object({
  ONTOPRAXIS_HOST: z.string().min(1).default("127.0.0.1"),
  PORT: z.coerce.number().int().positive().default(18600),
  DATABASE_URL: z.string().min(1),
  ONTOMATO_BASE_URL: z.string().url().default("http://127.0.0.1:8080"),
  /** Accept-Language sent on every request Praxis makes to Ontomato. */
  ONTOMATO_LANGUAGE: z.preprocess(
    blankToUndefined,
    z.string().min(1).default("zh-CN"),
  ),
  /** Internal data-engine base URL used for service administration and long-running authenticated Actions. */
  DATA_QUERY_BASE_URL: optionalUrl,
  /** Compatibility mode for single-domain deployments without control.praxis_domain rows. */
  ONTOMATO_DOMAIN_ID: optionalText,
  /**
   * Fallback when an Action carries no approvalMode. Existing installations have no such field,
   * so the safe default is human; a sandbox domain may set auto.
   */
  ONTOMATO_ACTION_DEFAULT_APPROVAL: z.enum(["auto", "human"]).default("human"),
  /** Shared HMAC key for the short-lived Case execution assertion sent to data-engine. */
  ONTOMATO_CASE_SIGNING_KEY: optionalText,
  /**
   * Whether business endpoints require the caller's platform credential (`tk` or `X-API-Key`).
   *
   * <p>On by default: every read and write runs strictly under the caller's own platform identity.
   * Turn it off only in isolated tests.</p>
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
  /** Legacy defaults used when a domain entry does not declare its own reader credentials. */
  ONTOPRAXIS_READER_ROLE: optionalText,
  ONTOPRAXIS_READER_PASSWORD: optionalText,
  /** Shared internal token for domain provisioning and /internal/praxis/* calls. */
  ONTOPRAXIS_ADMIN_TOKEN: optionalText,
  /** Master key for domain ledger configuration stored in control.praxis_domain. */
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
  singleSubject: string | null;
  readerRole: string | null;
  readerPassword: string | null;
}

export function loadConfig(env: NodeJS.ProcessEnv = process.env): Config {
  return schema.parse(env);
}

/**
 * Resolve the single-domain environment fallback when a domain is declared via env vars.
 */
export function loadLegacyDomainConfig(config: Config): DomainConfig | null {
  if (!config.ONTOMATO_DOMAIN_ID) return null;
  return {
    domainId: config.ONTOMATO_DOMAIN_ID,
    singleSubject: config.ONTOPRAXIS_SINGLE_SUBJECT ?? null,
    readerRole: config.ONTOPRAXIS_READER_ROLE ?? null,
    readerPassword: config.ONTOPRAXIS_READER_PASSWORD ?? null,
  };
}
