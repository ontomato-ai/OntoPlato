import { describe, expect, it, vi } from "vitest";
import type { PanelOwnerOperationDescriptor } from "@ontomato/contracts/panel-operations";
import type { PanelUploadDeclaration } from "@ontomato/contracts/panel-upload";
import { panelManifestSchema } from "@ontomato/contracts/panel-manifest";
import {
  stageMemberUploads, stageOperationUploads, validatePickedFiles, validateTotalUploadSize, type UploadTranslator,
} from "../core/operation-uploads";

const t: UploadTranslator = (key, params) => `${key}:${JSON.stringify(params ?? {})}`;

const multiZipDeclaration: PanelUploadDeclaration = {
  input: "/packages",
  accept: [{ mime: "application/zip", extension: ".zip" }],
  maxBytes: 100,
  maxFiles: 3,
  group: "market-packages",
};

function multiUploadDescriptor(): PanelOwnerOperationDescriptor {
  return {
    handlerRef: "market.apply",
    label: "Apply packages",
    kind: "action",
    effect: "write",
    batch: false,
    target: { source: "none" },
    inputSchema: { type: "object", properties: { packages: { type: "array" } } },
    resultSchema: { type: "object" },
    uploads: [multiZipDeclaration],
  };
}

describe("validatePickedFiles", () => {
  it("accepts multiple valid files within maxFiles and combined maxBytes", () => {
    const a = new File([new Uint8Array(40)], "a.zip", { type: "application/zip" });
    const b = new File([new Uint8Array(50)], "b.zip", { type: "application/zip" });
    expect(validatePickedFiles(multiZipDeclaration, [a, b], "en", t)).toBeNull();
  });

  it("rejects more files than maxFiles with platform.uploadTooMany", () => {
    const files = [1, 2, 3, 4].map((index) => new File([new Uint8Array(10)], `p${index}.zip`, { type: "application/zip" }));
    expect(validatePickedFiles(multiZipDeclaration, files, "en", t)).toContain("platform.uploadTooMany");
  });

  it("rejects combined byte size exceeding maxBytes with platform.uploadTooLarge", () => {
    const a = new File([new Uint8Array(60)], "a.zip", { type: "application/zip" });
    const b = new File([new Uint8Array(60)], "b.zip", { type: "application/zip" });
    expect(validatePickedFiles(multiZipDeclaration, [a, b], "en", t)).toContain("platform.uploadTooLarge");
  });

  it("rejects disallowed file extensions with platform.uploadInvalidType", () => {
    const bad = new File([new Uint8Array(10)], "notes.txt", { type: "text/plain" });
    expect(validatePickedFiles(multiZipDeclaration, [bad], "en", t)).toContain("platform.uploadInvalidType");
  });
});

describe("stageOperationUploads", () => {
  it("stages multiple File objects in one call and writes staged references to the input pointer", async () => {
    const a = new File([new Uint8Array(20)], "a.zip", { type: "application/zip" });
    const b = new File([new Uint8Array(30)], "b.zip", { type: "application/zip" });
    const uploadFile = vi.fn(async () => ({
      files: [
        { uploadId: "u-1", name: "a.zip", size: 20, mime: "application/zip" },
        { uploadId: "u-2", name: "b.zip", size: 30, mime: "application/zip" },
      ],
    }));

    const result = await stageOperationUploads({
      stager: { uploadFile },
      operationId: "marketPackages.apply",
      descriptor: multiUploadDescriptor(),
      input: { packages: [a, b] },
      target: null,
      t,
    });

    expect(uploadFile).toHaveBeenCalledTimes(1);
    expect(uploadFile).toHaveBeenCalledWith("marketPackages.apply", [a, b], { input: "/packages", target: null });
    expect(result.receipts).toHaveLength(2);
    expect(result.input).toEqual({
      packages: [
        { kind: "upload", uploadId: "u-1" },
        { kind: "upload", uploadId: "u-2" },
      ],
    });
  });

  it("leaves already-staged upload reference arrays untouched across grouped follow-up operations", async () => {
    const uploadFile = vi.fn();
    const stagedRefs = [
      { kind: "upload", uploadId: "u-1" },
      { kind: "upload", uploadId: "u-2" },
    ];

    const result = await stageOperationUploads({
      stager: { uploadFile },
      operationId: "marketPackages.apply",
      descriptor: multiUploadDescriptor(),
      input: { packages: stagedRefs, request: { operation: "install", artifact: { id: "app.a", version: "1.0.0" } } },
      target: null,
      t,
    });

    expect(uploadFile).not.toHaveBeenCalled();
    expect(result.receipts).toEqual([]);
    expect(result.input.packages).toEqual(stagedRefs);
  });
});


it("stages a member's selection for its declared anchor and publishes only the references as that member's output", async () => {
  const picked = [new File([new Uint8Array(20)], "a.zip", { type: "application/zip" })];
  const manifest = panelManifestSchema.parse({ state: {}, members: {
    upload: { target: { projectionId: "upload" }, upload: { member: "submit", operation: "apply", input: "/packages" } },
    submit: { target: { projectionId: "submit" } },
  } });
  const receipt = { uploadId: "00000000-0000-4000-8000-000000000001", name: "a.zip", size: 20, mime: "application/zip" };
  const uploadFile = vi.fn(async () => ({ files: [receipt] }));
  const setMemberOutput = vi.fn();
  const instance = { manifest, uploadFile, setMemberOutput, operationIdOf: (member: string, operation: string) => `${member}.${operation}` };
  expect(await stageMemberUploads(instance, "upload", multiZipDeclaration, picked, t)).toEqual([receipt]);
  expect(uploadFile).toHaveBeenCalledWith("submit.apply", picked, { input: "/packages", target: null });
  expect(setMemberOutput).toHaveBeenCalledWith("upload", "receipts", [{ kind: "upload", uploadId: receipt.uploadId }]);
});

describe("cross-slot uploadMaxTotalBytes validation", () => {
  const twoSlotDescriptor = (uploadMaxTotalBytes: number): PanelOwnerOperationDescriptor => ({
    handlerRef: "action.execute",
    label: "Run action",
    kind: "action",
    effect: "write",
    batch: false,
    target: { source: "none" },
    inputSchema: { type: "object" },
    resultSchema: { type: "object" },
    uploads: [
      { input: "/files/a", accept: "any", maxBytes: 2 * 1024 * 1024 },
      { input: "/files/b", accept: "any", maxBytes: 2 * 1024 * 1024 },
    ],
    uploadMaxTotalBytes,
  });

  it("rejects combined size across slots before calling uploadFile when total follows single limit", async () => {
    const fileA = new File([new Uint8Array(1.5 * 1024 * 1024)], "a.bin");
    const fileB = new File([new Uint8Array(1.5 * 1024 * 1024)], "b.bin");
    expect(validateTotalUploadSize([fileA, fileB], 2 * 1024 * 1024, "en", t)).toContain("platform.uploadTotalTooLarge");
    expect(validateTotalUploadSize([fileA, fileB], 3 * 1024 * 1024, "en", t)).toBeNull();

    const uploadFile = vi.fn();
    await expect(stageOperationUploads({
      stager: { uploadFile },
      operationId: "run.execute",
      descriptor: twoSlotDescriptor(2 * 1024 * 1024),
      input: { files: { a: fileA, b: fileB } },
      target: null,
      t,
    })).rejects.toThrow(/platform\.uploadTotalTooLarge/);
    expect(uploadFile).not.toHaveBeenCalled();
  });
});
