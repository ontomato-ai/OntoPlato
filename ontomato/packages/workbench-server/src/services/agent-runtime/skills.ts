import type { RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { runtimeRegisteredSkillSchema } from "@ontomato/contracts/agent-runtime-skills";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { readSkillPackage } from "../../core/skills/package";
import type { SkillPackage } from "../../core/skills/providers";

/** Push one standard package to the runtime, using the caller's verified domain. */
export async function publishSkillPackage(pkg: SkillPackage, domainId?: string) {
  if (pkg.skill.namespace.kind === "domain" && pkg.skill.namespace.domainId !== domainId)
    throw new Error("Verified domain is required for domain skill publication");
  return runtimeRegisteredSkillSchema.parse(await new RuntimeClient(domainId).request(
    "/v1/skills", "POST", pkg,
  ));
}

/** Publish a skill package verbatim without runtime-side overlays or mutations. */
export async function publishSkill(root: string, skill: RuntimeSkillRef, domainId?: string) {
  return publishSkillPackage(await readSkillPackage(root, skill), domainId);
}
