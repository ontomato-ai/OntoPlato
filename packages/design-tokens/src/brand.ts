import { contrastRatio, mix } from "./color";
import type { BrandColors, BrandSource } from "./index";

// LobeHub DESIGN.md / DESIGN.dark.md. Keep the product's categorical data colors independent of UI accents.
const primary = "#0869ed";
const light = {
  layout: "#f8f8f8", container: "#ffffff", secondary: "#fbfbfb", elevated: "#ffffff", spotlight: "#dddddd",
  text: "#080808", textSecondary: "#666666", textTertiary: "#999999", textQuaternary: "#bbbbbb",
  border: "#e3e3e3", borderSecondary: "#eeeeee", link: "#085acb",
  success: "#379d4a", warning: "#ee9e0b", danger: "#ec5e41", info: "#0072f5",
  fill: [12, 6, 3, 1.5] as const, edges: [11, 7] as const,
};
const dark = {
  layout: "#000000", container: "#0d0d0d", secondary: "#070707", elevated: "#1a1a1a", spotlight: "#2d2d2d",
  text: "#ffffff", textSecondary: "#aaaaaa", textTertiary: "#6f6f6f", textQuaternary: "#555555",
  border: "#202020", borderSecondary: "#1a1a1a", link: "#78b1ff",
  success: "#c4f042", warning: "#ffb224", danger: "#f4416c", info: "#60b1ff",
  fill: [16, 10, 6, 2] as const, edges: [8, 5.5] as const,
};

type NeutralPalette = Omit<typeof light, "fill" | "edges"> & {
  fill: readonly [number, number, number, number];
  edges: readonly [number, number];
};

function neutralAlpha(isDark: boolean, percent: number) {
  return `rgb(${isDark ? "255 255 255" : "0 0 0"} / ${percent}%)`;
}

function colors(tokens: NeutralPalette, isDark: boolean): BrandColors {
  const wash = (surface: string, percent: number) => mix(isDark ? "#ffffff" : "#000000", surface, 1 - percent / 100);
  const selected = (surface: string) => wash(surface, tokens.fill[1]);
  return {
    canvas: tokens.layout,
    surface: tokens.container,
    raised: tokens.elevated,
    sunken: tokens.secondary,
    hover: wash(tokens.container, tokens.fill[2]),
    line: tokens.borderSecondary,
    lineStrong: tokens.border,
    ink: tokens.text,
    ink2: tokens.text,
    muted: tokens.textSecondary,
    // Keep input hints readable; tertiary metadata retains LobeHub's quieter tone.
    placeholder: contrastRatio(tokens.textTertiary, tokens.container) >= 4.5 &&
      contrastRatio(tokens.textTertiary, tokens.elevated) >= 4.5 ? tokens.textTertiary : tokens.textSecondary,
    faint: tokens.textQuaternary,
    primary,
    primaryHover: mix(primary, "#080808", 0.08),
    primaryPress: mix(primary, "#080808", 0.16),
    onPrimary: "#ffffff",
    link: tokens.link,
    primarySoft: selected(tokens.container),
    rail: tokens.layout,
    panel: tokens.layout,
    workspace: tokens.container,
    railSelected: selected(tokens.layout),
    panelSelected: selected(tokens.layout),
    edge: neutralAlpha(isDark, tokens.edges[0]),
    accent: primary,
    accentInk: tokens.text,
    accentSoft: selected(tokens.container),
    success: tokens.success,
    successInk: mix(tokens.success, tokens.text, isDark ? 0 : 0.28),
    warning: tokens.warning,
    warningInk: mix(tokens.warning, tokens.text, isDark ? 0 : 0.54),
    danger: tokens.danger,
    dangerInk: mix(tokens.danger, tokens.text, isDark ? 0.24 : 0.30),
    info: tokens.info,
    infoInk: mix(tokens.info, tokens.text, isDark ? 0 : 0.22),
  };
}

export const ontomatoBrand: BrandSource = {
  light: colors(light, false),
  dark: colors(dark, true),
  dataviz: {
    light: ["#0869ed", "#28bd70", "#0aaeb2", "#ffb02e", "#e66b7a", "#8064c7", "#7bc8a4", "#8ab9fa"],
    dark: ["#438ff5", mix("#28bd70", "#ffffff", 0.25), "#32c6ca", "#ffb02e", "#f58fa7", "#ae96e8", "#7bc8a4", "#8ab9fa"],
  },
  datavizLabeled: true,
  sharedNavigationCanvas: true,
};

/** Legacy DataAgent report palette; isolated from the product workbench's general chart palette. */
export const dataAgentReportChartTheme = {
  color: ["#5B3FFF", "#36CFC9", "#FF9F43", "#06B6D4", "#F56C6C", "#7C66FF", "#00B894", "#FFD93D", "#6C5CE7", "#FD79A8"],
  textStyle: { color: "#1F2329" },
  visualMap: { inRange: { color: ["#E8F5FF", "#7FD3FF", "#36CFC9", "#5B3FFF", "#7C66FF", "#4328D9"] } },
} as const;

/** The product's light-mode chart theme for server-rendered charts. */
export const ontomatoChartTheme = {
  color: [...ontomatoBrand.dataviz.light],
  textStyle: { color: ontomatoBrand.light.ink },
  visualMap: { inRange: { color: [ontomatoBrand.dataviz.light[7], ontomatoBrand.light.primary] } },
} as const;

export function installPlatformAppearance(doc: Document = document) {
  const id = "ontomato-platform-appearance";
  const style = doc.getElementById(id) ?? Object.assign(doc.createElement("style"), { id });
  style.textContent = `:root { ${appearance("light")} } html.dark { ${appearance("dark")} }`;
  if (!style.isConnected) doc.head.append(style);
}

function appearance(mode: "light" | "dark") {
  const darkMode = mode === "dark";
  const tokens = darkMode ? dark : light;
  const [fill, secondary, tertiary, quaternary] = tokens.fill;
  const [border, divider] = tokens.edges;
  return `
    color-scheme: ${mode};
    --ui-canvas: ${tokens.layout};
    --ui-spotlight: ${tokens.spotlight};
    --ui-border: ${neutralAlpha(darkMode, border)};
    --ui-divider: ${neutralAlpha(darkMode, divider)};
    --ui-fill: ${neutralAlpha(darkMode, fill)};
    --ui-fill-secondary: ${neutralAlpha(darkMode, secondary)};
    --ui-fill-tertiary: ${neutralAlpha(darkMode, tertiary)};
    --ui-fill-quaternary: ${neutralAlpha(darkMode, quaternary)};
  `;
}
