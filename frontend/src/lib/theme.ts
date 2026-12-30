export type ThemeMode = "standard" | "one_question" | "compact";
export type ThemeFont = "vazirmatn" | "system" | "serif";
export type ThemeSpacing = "compact" | "comfortable" | "spacious";
export type ThemeLocale = "fa" | "en" | "fr";
export type ThemeLocaleMap = Partial<Record<ThemeLocale, string>>;

export interface ThemePalette {
  primary: string;
  background: string;
  accent: string;
  text: string;
}

export interface Theme {
  mode: ThemeMode;
  palette: ThemePalette;
  font: ThemeFont;
  spacing: ThemeSpacing;
  radius: number;
  logo_url: string;
  show_progress: boolean;
  show_back: boolean;
  welcome_title: ThemeLocaleMap;
  welcome_text: ThemeLocaleMap;
  completion_title: ThemeLocaleMap;
  completion_text: ThemeLocaleMap;
}

export interface ContrastWarning {
  key: string;
  foreground: string;
  background: string;
  ratio: number;
  minimum: number;
}

export const DEFAULT_THEME: Theme = {
  mode: "standard",
  palette: {
    primary: "#623371",
    background: "#faf7f2",
    accent: "#2f7d6d",
    text: "#322138",
  },
  font: "vazirmatn",
  spacing: "comfortable",
  radius: 16,
  logo_url: "",
  show_progress: true,
  show_back: true,
  welcome_title: {},
  welcome_text: {},
  completion_title: {},
  completion_text: {},
};

const HEX_COLOR = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/;
const MODES: ThemeMode[] = ["standard", "one_question", "compact"];
const FONTS: ThemeFont[] = ["vazirmatn", "system", "serif"];
const SPACINGS: ThemeSpacing[] = ["compact", "comfortable", "spacious"];
const LOCALES: ThemeLocale[] = ["fa", "en", "fr"];
const COLOR_KEYS: (keyof ThemePalette)[] = ["primary", "background", "accent", "text"];
const TEXT_KEYS = ["welcome_title", "welcome_text", "completion_title", "completion_text"] as const;
const MAX_TEXT = 500;
const MAX_LOGO = 500;

const FONT_STACKS: Record<ThemeFont, string> = {
  vazirmatn: "Vazirmatn, Tahoma, sans-serif",
  system: "system-ui, sans-serif",
  serif: "Georgia, serif",
};

const GAPS: Record<ThemeSpacing, string> = {
  compact: "0.75rem",
  comfortable: "1.5rem",
  spacious: "2rem",
};

export function isHexColor(value: unknown): value is string {
  return typeof value === "string" && HEX_COLOR.test(value.trim());
}

export function isValidLogoUrl(value: unknown): value is string {
  if (typeof value !== "string") return false;
  const url = value.trim();
  if (!url) return false;
  if (url.length > MAX_LOGO || /\s/.test(url)) return false;
  return /^https?:\/\/[^\s/]+/i.test(url);
}

function normalizeHex(value: unknown, fallback: string): string {
  if (!isHexColor(value)) return fallback;
  const hex = value.trim().toLowerCase();
  if (hex.length === 4) {
    return `#${hex[1]}${hex[1]}${hex[2]}${hex[2]}${hex[3]}${hex[3]}`;
  }
  return hex;
}

function cleanTextMap(input: unknown): ThemeLocaleMap {
  const result: ThemeLocaleMap = {};
  if (!input || typeof input !== "object" || Array.isArray(input)) return result;
  for (const locale of LOCALES) {
    const text = (input as Record<string, unknown>)[locale];
    if (typeof text === "string" && text.trim()) {
      result[locale] = text.slice(0, MAX_TEXT);
    }
  }
  return result;
}

/** Normalize arbitrary input into a bounded, complete Theme. Unknown keys are dropped. */
export function sanitizeTheme(input: unknown): Theme {
  const raw = input && typeof input === "object" && !Array.isArray(input)
    ? (input as Record<string, unknown>)
    : {};
  const paletteInput = raw.palette && typeof raw.palette === "object" && !Array.isArray(raw.palette)
    ? (raw.palette as Record<string, unknown>)
    : {};
  const palette: ThemePalette = { ...DEFAULT_THEME.palette };
  for (const key of COLOR_KEYS) {
    palette[key] = normalizeHex(paletteInput[key], DEFAULT_THEME.palette[key]);
  }
  const radiusRaw = raw.radius;
  let radius = DEFAULT_THEME.radius;
  if (typeof radiusRaw === "number" && Number.isFinite(radiusRaw)) {
    radius = Math.min(24, Math.max(0, Math.round(radiusRaw)));
  }
  const logoRaw = typeof raw.logo_url === "string" ? raw.logo_url.trim() : "";
  const logo_url = logoRaw && isValidLogoUrl(logoRaw) && logoRaw.length <= MAX_LOGO ? logoRaw : "";
  const theme: Theme = {
    mode: MODES.includes(raw.mode as ThemeMode) ? (raw.mode as ThemeMode) : DEFAULT_THEME.mode,
    palette,
    font: FONTS.includes(raw.font as ThemeFont) ? (raw.font as ThemeFont) : DEFAULT_THEME.font,
    spacing: SPACINGS.includes(raw.spacing as ThemeSpacing)
      ? (raw.spacing as ThemeSpacing)
      : DEFAULT_THEME.spacing,
    radius,
    logo_url,
    show_progress: typeof raw.show_progress === "boolean" ? raw.show_progress : DEFAULT_THEME.show_progress,
    show_back: typeof raw.show_back === "boolean" ? raw.show_back : DEFAULT_THEME.show_back,
    welcome_title: {},
    welcome_text: {},
    completion_title: {},
    completion_text: {},
  };
  for (const key of TEXT_KEYS) {
    theme[key] = cleanTextMap(raw[key]);
  }
  return theme;
}

/** Read `settings.theme` from a survey and fill in defaults for any missing fields. */
export function themeFromSettings(settings: Record<string, unknown> | undefined | null): Theme {
  const theme = settings && typeof settings === "object" ? settings.theme : undefined;
  return sanitizeTheme(theme);
}

/** Map a theme to CSS custom properties for inline `style`. */
export function themeCssVars(theme: Theme): Record<string, string> {
  const safe = sanitizeTheme(theme);
  return {
    "--pn-primary": safe.palette.primary,
    "--pn-bg": safe.palette.background,
    "--pn-accent": safe.palette.accent,
    "--pn-text": safe.palette.text,
    "--pn-radius": `${safe.radius}px`,
    "--pn-font": FONT_STACKS[safe.font],
    "--pn-gap": GAPS[safe.spacing],
  };
}

/** Pick a localized theme text: requested locale, then fa, then the first non-empty entry. */
export function themeText(map: ThemeLocaleMap | undefined, locale: string): string {
  if (!map || typeof map !== "object") return "";
  const direct = map[locale as ThemeLocale];
  if (typeof direct === "string" && direct.trim()) return direct;
  const fallback = map.fa;
  if (typeof fallback === "string" && fallback.trim()) return fallback;
  for (const key of LOCALES) {
    const value = map[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  return "";
}

function channel(value: number): number {
  const srgb = value / 255;
  return srgb <= 0.03928 ? srgb / 12.92 : Math.pow((srgb + 0.055) / 1.055, 2.4);
}

/** Parse #rgb or #rrggbb into [r, g, b] (0-255). */
export function hexToRgb(hex: string): [number, number, number] {
  if (!isHexColor(hex)) return [0, 0, 0];
  let raw = hex.trim().slice(1);
  if (raw.length === 3) raw = raw.split("").map((c) => c + c).join("");
  return [
    parseInt(raw.slice(0, 2), 16),
    parseInt(raw.slice(2, 4), 16),
    parseInt(raw.slice(4, 6), 16),
  ];
}

/** WCAG relative luminance of a hex color. */
export function relativeLuminance(hex: string): number {
  const [r, g, b] = hexToRgb(hex);
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

/** WCAG contrast ratio between two hex colors (1..21). */
export function contrastRatio(hex1: string, hex2: string): number {
  const l1 = relativeLuminance(hex1);
  const l2 = relativeLuminance(hex2);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

/** Return warnings for palette pairs that fall below WCAG AA thresholds. */
export function checkThemeContrast(theme: Theme): ContrastWarning[] {
  const safe = sanitizeTheme(theme);
  const { primary, background, accent, text } = safe.palette;
  const pairs: { key: string; foreground: string; background: string; minimum: number }[] = [
    { key: "textBackground", foreground: text, background, minimum: 4.5 },
    { key: "onPrimary", foreground: "#ffffff", background: primary, minimum: 4.5 },
    { key: "primaryBackground", foreground: primary, background, minimum: 3 },
    { key: "accentBackground", foreground: accent, background, minimum: 3 },
  ];
  const warnings: ContrastWarning[] = [];
  for (const pair of pairs) {
    const ratio = contrastRatio(pair.foreground, pair.background);
    if (ratio < pair.minimum) {
      warnings.push({
        ...pair,
        ratio: Math.round(ratio * 100) / 100,
      });
    }
  }
  return warnings;
}
