import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { marketBuiltinsFileSchema, type MarketBuiltinEntry, type MarketBuiltinsFile } from "@ontomato/contracts/market";
import { runtimeRoot } from "../../content/layout";

export const MARKET_BUILTINS_FILE = "market-builtins.json";

export function readMarketBuiltins(): MarketBuiltinsFile {
  const file = join(runtimeRoot(), MARKET_BUILTINS_FILE);
  if (!existsSync(file)) return { builtins: [] };
  const parsed = marketBuiltinsFileSchema.parse(JSON.parse(readFileSync(file, "utf8")));
  const seen = new Set<string>();
  for (const entry of parsed.builtins) {
    if (seen.has(entry.id)) throw new Error(`Duplicate built-in market identifier: ${entry.id}`);
    seen.add(entry.id);
  }
  return parsed;
}

export function marketBuiltinMap(): ReadonlyMap<string, MarketBuiltinEntry> {
  return new Map(readMarketBuiltins().builtins.map(entry => [entry.id, entry]));
}
