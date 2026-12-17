import type {
  MarketChoices, MarketFacts, MarketInputTarget, MarketInstallation, MarketIssue, MarketPostInstallGuidance, MarketScope,
} from "@ontomato/contracts/market";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import type { MarketManifest, MarketPackage, MarketPackageInput } from "./manifest";

export type MarketActor = { userId: string; credentials: AssistantCredentials; scope: MarketScope };

export interface MarketOwnerInputCandidate {
  target: MarketInputTarget;
  label: string;
  unavailable?: string;
  // Package candidates reported by an owner have already passed its access and running-availability checks.
  package?: { id: string; version: string; provides: readonly string[] };
}

export interface MarketOwnerPreflight {
  prepared?: unknown;
  candidates: ReadonlyMap<string, readonly MarketOwnerInputCandidate[]>;
  issues: readonly MarketIssue[];
  impacts: readonly MarketIssue[];
}

export interface MarketInstallContext {
  actor: MarketActor;
  package: MarketPackage;
  previous?: MarketInstallation;
  choices: MarketChoices;
  available: readonly MarketManifest[];
}

export function marketRequestedInput(context: MarketInstallContext, key: string) {
  const { inputs } = context.choices;
  return inputs && Object.hasOwn(inputs, key) ? inputs[key] : context.previous?.inputs[key];
}

export type PendingMarketInstallation = Omit<MarketInstallation, keyof MarketFacts>;

export interface MarketOwnerInstallCommand extends MarketInstallContext {
  prepared?: unknown;
  installation: PendingMarketInstallation;
  dependencies: ReadonlyMap<string, MarketInstallation>;
}

export interface MarketUninstallContext {
  actor: MarketActor;
  installation: MarketInstallation;
}

/** Owners check native format, supported scope, dependencies, permissions, publication, and live references. */
export interface MarketOwner {
  /** Transactional owners commit DB rows with their writes; disk owners persist on disk without DB rows; after-owner writes DB rows after apply. */
  recording: "transactional" | "after-owner" | "disk";
  /** Optional deterministic instance ID for disk-backed plugins without a DB installation row. */
  instanceIdFor?(pack: MarketPackage): string;
  /** Canonical input target shape produced when another package binds to an installed instance of this owner. */
  dependencyTarget?(installation: MarketInstallation): MarketInputTarget;
  /** Lists already-installed package candidates available to `actor` for the given package inputs. */
  installedPackageCandidates?(
    actor: MarketActor,
    inputs: readonly MarketPackageInput[],
  ): Promise<ReadonlyMap<string, readonly MarketOwnerInputCandidate[]>>;
  preflight(context: MarketInstallContext): Promise<MarketOwnerPreflight>;
  installOrReplace(command: MarketOwnerInstallCommand): Promise<MarketFacts & {
    restartRequired: boolean;
    guidance?: MarketPostInstallGuidance;
  }>;
  preflightUninstall(context: MarketUninstallContext): Promise<{
    issues: readonly MarketIssue[];
    impacts: readonly MarketIssue[];
  }>;
  uninstall(context: MarketUninstallContext): Promise<{
    restartRequired: boolean;
    guidance?: MarketPostInstallGuidance;
  }>;
}
