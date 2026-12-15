// 构建完成后 payload 是执行包，编辑与重新发布需要其中的 manifest；构建中则是原始清单。
export function scriptAssetManifest(asset) {
  const payload = asset?.payload
  return payload?.manifest || payload || {}
}
