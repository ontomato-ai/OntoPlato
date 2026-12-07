/**
 * Wall-clock and CPU limit of a single code execution inside a turn (not a deadline on the turn itself).
 * It is not a setting, so it has no storage and no interface (a stored value of the retired system model
 * configuration is ignored).
 */
export const QUERY_TIMEOUT_MS = 10 * 60 * 1000;

export function getQueryTimeoutMs(): number {
  return QUERY_TIMEOUT_MS;
}
