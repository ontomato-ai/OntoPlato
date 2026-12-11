export function storedPanelAuthoringDefinition(definition: Record<string, unknown>) {
  const manifest = definition.manifest as Record<string, unknown>;
  if (!manifest || !Object.hasOwn(manifest, "commands")) return definition;
  const { commands: _removed, ...current } = manifest;
  return { ...definition, manifest: current };
}
