import { inspectApplicationPayload } from "../app-builder/application-package";
import { validateApplicationInputs, validateApplicationProvides } from "../app-builder/market-inputs";
import { readCurrentAppSdkRelease } from "../app-builder/sdk";
import { inspectMarketComponentPackage } from "../component-packages/market-owner";
import { inspectMarketSkillPackage } from "../skills/market-owner";
import { inspectExecutionEnginePackage } from "./execution-engine-package";
import { inspectJavaPluginPackage } from "./java-plugin-package";
import { MarketPackageError, type MarketKind, type MarketPackage } from "./manifest";

/** An owner's offline check of its original payload and the market declarations that describe it. */
export interface MarketPublicationOwner {
  inspectPayload(pack: MarketPackage): Promise<void> | void;
}

const owners: Partial<Record<MarketKind, MarketPublicationOwner>> = {
  application: {
    async inspectPayload({ manifest, files }) {
      const { manifest: sdk } = await readCurrentAppSdkRelease();
      const application = inspectApplicationPayload(files, sdk);
      validateApplicationProvides(application, manifest.provides);
      validateApplicationInputs(application, manifest.inputs);
    },
  },
  "component-package": {
    async inspectPayload(pack) {
      await inspectMarketComponentPackage(pack);
    },
  },
  skill: {
    inspectPayload(pack) {
      inspectMarketSkillPackage(pack);
    },
  },
  "identity-plugin": {
    inspectPayload(pack) {
      inspectJavaPluginPackage(pack, { checkApiCompatibility: true });
    },
  },
  "data-adapter": {
    inspectPayload(pack) {
      inspectJavaPluginPackage(pack, { checkApiCompatibility: true });
    },
  },
  "execution-engine-adapter": {
    inspectPayload(pack) {
      inspectExecutionEnginePackage(pack, { checkApiCompatibility: true });
    },
  },
};

export async function inspectMarketPublication(pack: MarketPackage): Promise<void> {
  const owner = owners[pack.manifest.kind];
  if (!owner) {
    throw new MarketPackageError(
      `Original format check for ${pack.manifest.kind} is not registered. Its owner must connect to the market before publication.`,
    );
  }
  await owner.inspectPayload(pack);
}
