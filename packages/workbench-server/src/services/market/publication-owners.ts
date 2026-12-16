import { inspectApplicationPayload } from "../app-builder/application-package";
import { validateApplicationInputs, validateApplicationProvides } from "../app-builder/market-inputs";
import { readCurrentAppSdkRelease } from "../app-builder/sdk";
import { inspectComponentPackage } from "../component-packages/release";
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
    async inspectPayload({ files }) {
      const [first, ...rest] = [...files].map(([path, bytes]) => ({ path, bytes: new Uint8Array(bytes) }));
      await inspectComponentPackage({ mode: "inspect", files: [first, ...rest] });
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
