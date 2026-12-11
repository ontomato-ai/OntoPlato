import { inject, toValue, type MaybeRefOrGetter } from "vue";
import {
  canOpenEntryAddress,
  entryTargetsKey,
  panelContextKey,
  provideEntryTargets,
  type EntryTargetMap,
  type PanelContext,
} from "@ontomato/panel-runtime/core/context";
import type {
  PlatformChildFieldReference,
  PlatformFieldReference,
} from "@ontomato/panel-runtime/core/platform-objects";

export { entryTargetsKey, provideEntryTargets, type EntryTargetMap };

export interface ReferenceOpenabilityOptions {
  targetPath?: string | null;
  memberKey?: string | null;
  fieldKey?: string | null;
}

/** Projects a child object reference onto its owning parent reference for entry-target lookup. */
export function childReferenceTarget(reference: PlatformChildFieldReference): PlatformFieldReference {
  return {
    className: reference.parent.objectType,
    primaryKey: reference.parent.primaryKey,
    label: reference.label || reference.primaryKey,
  };
}

/**
 * Resolves the explicit target entry path for an object reference.
 * Precedence: explicit `targetPath` > local `targetPaths` > panel-provided targets (`provideEntryTargets`).
 * Returns `null` when no explicit target entry path was supplied.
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
 * and list/graph components) to decide whether an explicit entry address or mapped object reference is openable.
 */
export function useEntryOpenable(localTargets?: MaybeRefOrGetter<EntryTargetMap | null | undefined>) {
  const panel = inject(panelContextKey, null);
  const provided = inject(entryTargetsKey, null);

  function canOpen(address: string | null | undefined): boolean {
    return isEntryAddressOpenable(address, panel);
  }

  function hasLocalNavigateOutput(memberKey?: string | null, fieldKey?: string | null): boolean {
    if (!panel || !memberKey) return false;
    const outputs = panel.manifest.members[memberKey]?.outputs;
    return Boolean((fieldKey && outputs?.[fieldKey]) || outputs?.navigate);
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
    optionsOrTargetPath?: string | null | ReferenceOpenabilityOptions,
  ): boolean {
    const options: ReferenceOpenabilityOptions =
      typeof optionsOrTargetPath === "string" || optionsOrTargetPath === null
        ? { targetPath: optionsOrTargetPath }
        : (optionsOrTargetPath ?? {});
    if (hasLocalNavigateOutput(options.memberKey, options.fieldKey)) return true;
    if (options.targetPath !== undefined && options.targetPath !== null) {
      return canOpen(options.targetPath);
    }
    const target = resolveReferenceTarget(reference);
    // References without an explicit entry target are not guessed to a platform route.
    if (target === null) return true;
    return canOpen(target);
  }

  return {
    panel,
    canOpen,
    hasLocalNavigateOutput,
    resolveReferenceTarget,
    canOpenReference,
  };
}
