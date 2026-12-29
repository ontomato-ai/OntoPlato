import { z } from "zod";

const instant = z.string().trim().refine(
  (value) => value !== "" && !Number.isNaN(Date.parse(value)),
  "Expected an ISO 8601 instant",
);

export const modelCallStatsQuerySchema = z
  .object({
    from: instant.optional(),
    to: instant.optional(),
  })
  .strict();

export type ModelCallStatsQuery = z.infer<typeof modelCallStatsQuerySchema>;

export interface ModelCallStatsRow {
  model: string;
  provider: string;
  engine: string;
  calls: number;
  failures: number;
  aborted: number;
  durationMs: number;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
}

export interface ModelCallDailyRow {
  date: string;
  calls: number;
  failures: number;
  durationMs: number;
  totalTokens: number;
}

export interface ModelCallStats {
  domainId: string;
  from: string | null;
  to: string | null;
  totalCalls: number;
  totalFailures: number;
  totalAborted: number;
  totalDurationMs: number;
  totalTokens: number;
  byModel: ModelCallStatsRow[];
  byDay: ModelCallDailyRow[];
}

const statsRowSchema = z.object({
  model: z.string(),
  provider: z.string(),
  engine: z.string(),
  calls: z.number().int().nonnegative(),
  failures: z.number().int().nonnegative(),
  aborted: z.number().int().nonnegative(),
  durationMs: z.number().nonnegative(),
  inputTokens: z.number().nonnegative(),
  outputTokens: z.number().nonnegative(),
  totalTokens: z.number().nonnegative(),
});

const dailyRowSchema = z.object({
  date: z.string(),
  calls: z.number().int().nonnegative(),
  failures: z.number().int().nonnegative(),
  durationMs: z.number().nonnegative(),
  totalTokens: z.number().nonnegative(),
});

export const modelCallStatsSchema = z.object({
  domainId: z.string(),
  from: z.string().nullable(),
  to: z.string().nullable(),
  totalCalls: z.number().int().nonnegative(),
  totalFailures: z.number().int().nonnegative(),
  totalAborted: z.number().int().nonnegative(),
  totalDurationMs: z.number().nonnegative(),
  totalTokens: z.number().nonnegative(),
  byModel: z.array(statsRowSchema),
  byDay: z.array(dailyRowSchema),
});
