import type { Response } from "express";

export function sendAssetBytes(res: Response, asset: { bytes: Buffer; mime: string }) {
  res.set({
    "Content-Type": asset.mime,
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
  }).send(asset.bytes);
}
