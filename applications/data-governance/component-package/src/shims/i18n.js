export function t(key, params) {
  let text = String(key ?? "");
  if (Array.isArray(params)) {
    params.forEach((value, index) => {
      text = text.replaceAll(`{${index}}`, String(value ?? ""));
    });
  } else if (params && typeof params === "object") {
    Object.entries(params).forEach(([k, value]) => {
      text = text.replaceAll(`{${k}}`, String(value ?? ""));
    });
  }
  return text;
}
export default { t };
