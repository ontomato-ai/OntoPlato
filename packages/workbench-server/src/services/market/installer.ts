import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import { resolveLocale } from "../../i18n";
import { marketText } from "./text";
import { randomUUID } from "node:crypto";
import {
  marketKindSupportsScope,
  type MarketAcquisition, type MarketApplyRequest, type MarketApplyResponse, type MarketInputPreflight,
  type MarketInputTarget, type MarketInstallation, type MarketInstallReceipt, type MarketIssue, type MarketPlanStep,
  type MarketUninstallPreflight, type MarketUninstallReceipt,
} from "@ontomato/contracts/market";
import { HttpError } from "../../utils/errors";
import { marketRequirementRefusal, matchesMarketRequirement, resolveMarketDependencies, type MarketRequirement } from "./dependencies";
import type { MarketInstallationStore } from "./installation-store";
import { marketKindOf, type MarketKind, type MarketPackage } from "./manifest";
import { marketRequestedInput, type MarketActor, type MarketInstallContext, type MarketOwner, type MarketUninstallContext } from "./owners";

interface PlannedPackage {
  context: MarketInstallContext;
  owner: MarketOwner;
  step: MarketPlanStep;
  requirements: MarketRequirement[];
  prepared?: unknown;
}

function sameTarget(a: MarketInputTarget, b: MarketInputTarget): boolean {
  const sameScope = a.scope.kind === b.scope.kind &&
    (a.scope.kind !== "domain" || (b.scope.kind === "domain" && a.scope.domainId === b.scope.domainId));
  if (!sameScope) return false;
  if (a.installationId && b.installationId) return a.installationId === b.installationId;
  return a.id === b.id && a.installationId === b.installationId;
}

function inputIssue(input: MarketPackage["manifest"]["inputs"][number], code: string, message: string): MarketIssue {
  return { input: input.key, usePoints: input.usePoints, code, message };
}

export class MarketApplyFailure extends Error {
  constructor(
    readonly completed: readonly MarketInstallReceipt[],
    readonly failed: { id: string; version: string },
    readonly ownerApplied: boolean,
    cause: unknown,
  ) {
    super("Market package operation failed", { cause });
  }
}

export class MarketInstaller {
  constructor(
    private readonly owners: ReadonlyMap<MarketKind, MarketOwner>,
    private readonly storage: MarketInstallationStore,
    private readonly platformVersion: () => string,
  ) {}

  async preflight(actor: MarketActor, request: MarketApplyRequest, packages: readonly MarketPackage[]) {
    return (await this.plan(actor, request, packages)).map(item => item.step);
  }

  async apply(actor: MarketActor, request: MarketApplyRequest, packages: readonly MarketPackage[],
    acquisition: MarketAcquisition): Promise<MarketApplyResponse> {
    const plan = await this.plan(actor, request, packages);
    if (plan.some(item => item.step.issues.length)) {
      throw new HttpError(409, marketText(actor.credentials.locale, "applyPreflightBlocked"), "MARKET_PREFLIGHT_BLOCKED",
        { plan: plan.map(item => item.step) });
    }
    const completed: MarketInstallReceipt[] = [];
    const installed = new Map<string, MarketInstallation>();
    for (const { context, owner, step, prepared } of plan) {
      const { id, title, version, platformRange, checksum, sourceLevel } = context.package.manifest;
      const inputs: Array<[string, MarketInstallation["inputs"][string]]> = [];
      const declarations = new Map(context.package.manifest.inputs.map(item => [item.key, item]));
      const dependencies = new Map<string, MarketInstallation>();
      for (const input of step.inputs) {
        const declaration = declarations.get(input.key)!;
        const dependencyKey = declaration.type === "site" ? declaration.dependsOn?.[0] : undefined;
        const objectType = dependencyKey && step.inputs.find(candidate => candidate.key === dependencyKey)?.selected?.id;
        const details = { inputType: declaration.type === "site" ? declaration.inputType : "PACKAGE",
          ...(objectType && { objectType }), usePoints: declaration.usePoints };
        if (input.selected) inputs.push([input.key, { ...input.selected, ...details }]);
        if (input.planned) {
          const dependency = installed.get(input.planned.id)!;
          dependencies.set(input.key, dependency);
          const dependencyOwner = this.owners.get(marketKindOf(dependency.id));
          const target = dependencyOwner?.dependencyTarget?.(dependency) ?? {
            id: dependency.id,
            scope: dependency.scope,
            installationId: dependency.instanceId,
          };
          inputs.push([input.key, { ...target, ...details }]);
        }
      }
      const installation = {
        instanceId: context.previous?.instanceId ?? owner.instanceIdFor?.(context.package) ?? randomUUID(),
        id, title, version, platformRange, checksum, sourceLevel, acquisition,
        scope: actor.scope, inputs: Object.fromEntries(inputs),
      };
      let ownerApplied = false;
      try {
        const { restartRequired, guidance, ...facts } = await owner.installOrReplace({ ...context, prepared, installation, dependencies });
        ownerApplied = true;
        const record = { ...installation, ...facts };
        const saved = owner.recording === "after-owner"
          ? await this.storage.save(actor.credentials, record, context.previous !== undefined)
          : record;
        installed.set(id, saved);
        completed.push({ installation: saved, restartRequired, ...(guidance && { guidance }) });
      } catch (cause) {
        throw new MarketApplyFailure(completed, step.artifact, ownerApplied, cause);
      }
    }
    return { completed };
  }

  async preflightUninstall(actor: MarketActor, instanceId: string): Promise<MarketUninstallPreflight> {
    const { owner, context } = await this.uninstallContext(actor, instanceId);
    return { installation: context.installation, ...await owner.preflightUninstall(context) };
  }

  async uninstall(actor: MarketActor, instanceId: string): Promise<MarketUninstallReceipt> {
    const { owner, context } = await this.uninstallContext(actor, instanceId);
    const check = await owner.preflightUninstall(context);
    if (check.issues.length) {
      throw new HttpError(409, marketText(actor.credentials.locale, "uninstallPreflightBlocked"),
        "MARKET_PREFLIGHT_BLOCKED", { installation: context.installation, ...check });
    }
    const { restartRequired, guidance } = await owner.uninstall(context);
    if (owner.recording === "after-owner") {
      try {
        await this.storage.delete(actor.credentials, instanceId);
      } catch (cause) {
        const { id, version } = context.installation;
        throw new MarketApplyFailure([], { id, version }, true, cause);
      }
    }
    return { instanceId, restartRequired, ...(guidance && { guidance }) };
  }

  private async uninstallContext(actor: MarketActor, instanceId: string): Promise<{
    owner: MarketOwner; context: MarketUninstallContext;
  }> {
    const installation = await this.storage.get(actor.credentials, instanceId);
    return { owner: this.owner(marketKindOf(installation.id), actor.credentials.locale), context: { actor, installation } };
  }

  private owner(kind: MarketKind, locale?: string): MarketOwner {
    const owner = this.owners.get(kind);
    if (!owner) throw new HttpError(422, marketText(locale, "ownerUnavailable", { kind }), "MARKET_OWNER_UNAVAILABLE");
    return owner;
  }

  private async plan(actor: MarketActor, request: MarketApplyRequest, packages: readonly MarketPackage[]) {
    const { locale } = actor.credentials;
    const root = packages.find(({ manifest }) => manifest.id === request.artifact.id && manifest.version === request.artifact.version);
    if (!root) throw new HttpError(400, marketText(locale, "rootMissing"), "MARKET_PACKAGE_MISSING");
    const previous = request.operation === "upgrade"
      ? await this.storage.get(actor.credentials, request.instanceId, { kind: root.manifest.kind, scope: actor.scope.kind })
      : undefined;
    if (previous && (previous.id !== root.manifest.id || (previous.version === root.manifest.version && previous.checksum !== root.manifest.checksum))) {
      throw new HttpError(409, marketText(locale, "upgradeMismatch"), "MARKET_UPGRADE_MISMATCH");
    }
    const available = packages.map(item => item.manifest);
    const drafts = new Map<MarketPackage, PlannedPackage>();
    const scopedByKind = new Map<MarketKind, readonly MarketInstallation[]>();
    const findSingleInstancePrevious = async (packageFile: MarketPackage): Promise<MarketInstallation | undefined> => {
      if (packageFile === root && previous) return previous;
      const kind = packageFile.manifest.kind;
      if (kind === "application") return undefined;
      if (!marketKindSupportsScope(kind, actor.scope.kind)) return undefined;
      let scopedInstallations = scopedByKind.get(kind);
      if (!scopedInstallations) {
        scopedInstallations = (await this.storage.list(actor.credentials, { kind, scope: actor.scope.kind }))?.installations ?? [];
        scopedByKind.set(kind, scopedInstallations);
      }
      const existing = scopedInstallations.find(item => item.id === packageFile.manifest.id);
      if (existing && existing.version === packageFile.manifest.version
          && existing.checksum !== packageFile.manifest.checksum) {
        throw new HttpError(409, marketText(locale, "upgradeMismatch"), "MARKET_UPGRADE_MISMATCH");
      }
      return existing;
    };
    const graph = await resolveMarketDependencies(root, packages, actor.scope.kind, this.platformVersion(), async packageFile => {
      let draft = drafts.get(packageFile);
      if (!draft) {
        draft = await this.preflightPackage({
          actor, package: packageFile, available,
          previous: await findSingleInstancePrevious(packageFile),
          choices: request.choices?.[packageFile.manifest.id] ?? {},
        });
        drafts.set(packageFile, draft);
      }
      return draft.requirements;
    }, locale);
    return graph.ordered.map(packageFile => {
      const draft = drafts.get(packageFile)!;
      for (const requirement of draft.requirements) {
        const candidate = graph.selected.get(requirement.id);
        if (!candidate || !matchesMarketRequirement(candidate, requirement, actor.scope.kind)) continue;
        const input = draft.step.inputs.find(item => item.key === requirement.input)!;
        input.planned = { id: requirement.id, version: candidate.manifest.version };
      }
      return draft;
    });
  }

  private async preflightPackage(context: MarketInstallContext): Promise<PlannedPackage> {
    const { id, version, kind, inputs, title, description } = context.package.manifest;
    const artifact = { id, version };
    const { locale } = context.actor.credentials;
    const owner = this.owner(kind, locale);
    const checkout = await owner.preflight(context);
    const issues = [...checkout.issues];
    const inputPlans: MarketInputPreflight[] = [];
    const requirements: MarketRequirement[] = [];
    const requestedInputs = context.choices.inputs ?? {};
    const inputsByKey = new Map(inputs.map(item => [item.key, item]));
    for (const key of Object.keys(requestedInputs)) {
      if (!inputsByKey.has(key)) throw new HttpError(400, `Unknown market input: ${key}`, "INVALID_REQUEST");
    }
    for (const input of inputs) {
      const { key, required, usePoints, disableWhenMissing } = input;
      const title = localizedApplicationText(input.names, resolveLocale(locale)) ?? input.title;
      const candidates = (checkout.candidates.get(key) ?? []).map(({ target, label, unavailable, package: provided }) => {
        let reason = unavailable;
        if (input.type === "package" && !reason) {
          const key = provided?.id === input.id ? marketRequirementRefusal(provided, input, target.scope.kind) : "differentPackage";
          if (key) reason = marketText(locale, key, { range: input.versionRange });
        }
        return { target, label, ...(provided && { version: provided.version }), ...(reason && { unavailable: reason }) };
      });
      const available = candidates.filter(candidate => !candidate.unavailable);
      const plan: MarketInputPreflight = {
        key, title, required, usePoints, candidates, type: input.type,
        ...(disableWhenMissing && { disableWhenMissing }),
        ...(input.type === "site" && { inputType: input.inputType, constraints: input.constraints,
          ...(input.dependsOn && { dependsOn: input.dependsOn }) }),
      };
      inputPlans.push(plan);
      const explicit = Object.hasOwn(requestedInputs, key);
      const requested = marketRequestedInput(context, key);
      if (requested) {
        plan.selected = available.find(candidate => sameTarget(candidate.target, requested))?.target;
        if (plan.selected) continue;
        issues.push(inputIssue(input, "MARKET_INPUT_UNAVAILABLE", marketText(locale, "inputUnavailable")));
        continue;
      }
      if (explicit) {
        if (required) issues.push(inputIssue(input, "MARKET_INPUT_REQUIRED", marketText(locale, "inputRequired")));
        continue;
      }
      if (input.type === "package") {
        if (available.length === 1) {
          plan.selected = available[0].target;
        } else if (available.length > 1) {
          issues.push(inputIssue(input, "MARKET_INPUT_CHOICE_REQUIRED", marketText(locale, "inputChoiceRequired")));
        } else {
          requirements.push({ id: input.id, from: artifact, input: key, required,
            versionRange: input.versionRange, scopes: input.scopes, uses: input.uses });
        }
      } else if (required) {
        issues.push(inputIssue(input, "MARKET_INPUT_REQUIRED", marketText(locale, "inputRequired")));
      }
    }
    return { context, owner, requirements, prepared: checkout.prepared, step: {
      artifact, title, description, scope: context.actor.scope, inputs: inputPlans, issues, impacts: checkout.impacts,
    } };
  }
}
