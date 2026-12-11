import { inject, toValue, type MaybeRefOrGetter } from "vue";
import {
  canOpenEntryAddress,
  entryTargetsKey,
  panelContextKey,
  provideEntryTargets,
  type EntryTargetMap,
  type PanelContext,
} from "@ontomato/panel-runtime/core/context";
import type { PlatformFieldReference } from "@ontomato/panel-runtime/core/platform-objects";

export { entryTargetsKey, provideEntryTargets, type EntryTargetMap };

/**
 * Default platform entry paths for cross-entry object references.
 * In-page modal references (such as `platform:OrgPosition`) are intentionally omitted so they remain local actions.
 */
export const DEFAULT_OBJECT_ENTRY_PATHS: Readonly<Record<string, string>> = Object.freeze({
  "platform:ObjectType": "/ontology/objects",
  "platform:RelationType": "/ontology/relations/detail",
  "platform:MetricView": "/ontology/metric-views/detail",
  "platform:Function": "/ontology/functions/detail",
  "platform:Action": "/ontology/actions/detail",
  "platform:Skill": "/ontology/skills/detail",
  "platform:ProductProjection": "/ontology/projections/detail",
  "platform:ProductPanel": "/ontology/panels/detail",
  "platform:Application": "/ontology/applications/detail",
  "platform:AgentDefinition": "/ontology/agents/detail",
  "platform:User": "/permissions/members/detail",
  "platform:Role": "/permissions/roles/detail",
  "platform:PermissionPolicy": "/permissions/policies/detail",
  "platform:OrgUnit": "/permissions/organization",
  "platform:Dashboard": "/dashboards",
  "platform:ScheduledTask": "/schedules",
  "platform:AutotestCaseSet": "/ops/autotest",
  "platform:AutotestRun": "/ops/autotest/results",
});

const CUSTOMER_OBJECT_DETAIL_PATH = "/browser/views";

/**
 * Resolves the target entry path for an object reference.
 * Precedence: explicit `targetPath` > local `targetPaths` > panel-provided targets > default platform map > customer object detail.
 * Returns `null` when the reference has no mapped cross-entry destination (e.g. an in-page modal target).
 */
export function resolveReferenceEntryPath(
  reference: Pick<PlatformFieldReference, "className" | "primaryKey"> | null | undefined,
  options: {
    targetPath?: string | null;
    localTargets?: EntryTargetMap | null;
    providedTargets?: EntryTargetMap | null;
  } = {},
): string | null {
  const explicit = typeof options.targetPath === "string" ? options.targetPath.trim() : "";
  if (explicit) return explicit;
  const className = reference?.className?.trim();
  if (!className) return null;
  if (options.localTargets && Object.hasOwn(options.localTargets, className)) {
    const mapped = options.localTargets[className];
    return typeof mapped === "string" && mapped.trim() ? mapped.trim() : null;
  }
  if (options.providedTargets && Object.hasOwn(options.providedTargets, className)) {
    const mapped = options.providedTargets[className];
    return typeof mapped === "string" && mapped.trim() ? mapped.trim() : null;
  }
  if (Object.hasOwn(DEFAULT_OBJECT_ENTRY_PATHS, className)) {
    return DEFAULT_OBJECT_ENTRY_PATHS[className]!;
  }
  if (!className.startsWith("platform:")) {
    return CUSTOMER_OBJECT_DETAIL_PATH;
  }
  return null;
}

/** Evaluates whether a target platform entry address can be opened under the given panel context or host port. */
export function isEntryAddressOpenable(
  address: string | null | undefined,
  panel?: PanelContext | null,
): boolean {
  const trimmed = typeof address === "string" ? address.trim() : "";
  if (!trimmed) return false;
  return panel?.canOpenEntry ? panel.canOpenEntry(trimmed) : canOpenEntryAddress(trimmed);
}

/**
 * Shared composable for SDK components (`EntryLink`, `ObjectSummary`, `ObjectRefCard`, `TypedValue`, `RecordTemplate`,
 * and list/graph components) to decide whether a target entry or object reference is openable by the current reader.
 */
export function useEntryOpenable(localTargets?: MaybeRefOrGetter<EntryTargetMap | null | undefined>) {
  const panel = inject(panelContextKey, null);
  const provided = inject(entryTargetsKey, null);

  function canOpen(address: string | null | undefined): boolean {
    return isEntryAddressOpenable(address, panel);
  }

  function resolveReferenceTarget(
    reference: Pick<PlatformFieldReference, "className" | "primaryKey"> | null | undefined,
    explicitTargetPath?: string | null,
  ): string | null {
    return resolveReferenceEntryPath(reference, {
      targetPath: explicitTargetPath,
      localTargets: localTargets ? toValue(localTargets) : null,
      providedTargets: provided ? toValue(provided) : null,
    });
  }

  function canOpenReference(
    reference: Pick<PlatformFieldReference, "className" | "primaryKey"> | null | undefined,
    explicitTargetPath?: string | null,
  ): boolean {
    if (explicitTargetPath !== undefined && explicitTargetPath !== null) {
      return canOpen(explicitTargetPath);
    }
    const target = resolveReferenceTarget(reference);
    // Unmapped references (such as in-page modal targets) are not cross-entry links and stay interactive.
    if (target === null) return true;
    return canOpen(target);
  }

  return {
    panel,
    canOpen,
    resolveReferenceTarget,
    canOpenReference,
  };
}
