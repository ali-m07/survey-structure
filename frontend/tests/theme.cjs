const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("typescript");

const source = fs.readFileSync(require.resolve("../src/lib/theme.ts"), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
});
const lib = {};
new Function("exports", outputText)(lib);

// Contrast math: black on white is the maximum 21:1.
assert.equal(Math.round(lib.contrastRatio("#000000", "#ffffff")), 21);
assert.equal(lib.contrastRatio("#fff", "#000"), lib.contrastRatio("#000000", "#ffffff"));
assert.equal(Math.round(lib.contrastRatio("#ffffff", "#ffffff")), 1);
// Brand purple on white is roughly 9.4:1 (WCAG AA and AAA for large text pass).
const brandOnWhite = lib.contrastRatio("#623371", "#ffffff");
assert.ok(brandOnWhite > 9 && brandOnWhite < 10, `unexpected ratio ${brandOnWhite}`);
// Text on the warm background passes AA.
assert.ok(lib.contrastRatio("#322138", "#faf7f2") > 4.5);
// Low contrast pairs are flagged.
assert.ok(lib.contrastRatio("#eeeeee", "#ffffff") < 1.5);

// Defaults and settings extraction.
const defaults = lib.DEFAULT_THEME;
assert.equal(defaults.mode, "standard");
assert.equal(defaults.palette.primary, "#623371");
assert.equal(defaults.palette.text, "#322138");
assert.equal(defaults.font, "vazirmatn");
assert.equal(defaults.spacing, "comfortable");
assert.equal(defaults.radius, 16);
assert.equal(defaults.show_progress, true);
assert.equal(defaults.show_back, true);

const fromEmpty = lib.themeFromSettings({});
assert.deepEqual(fromEmpty, defaults);
const fromSettings = lib.themeFromSettings({
  theme: { mode: "one_question", palette: { primary: "#123456" }, radius: 99, font: "bogus", logo_url: "javascript:alert(1)" },
});
assert.equal(fromSettings.mode, "one_question");
assert.equal(fromSettings.palette.primary, "#123456");
assert.equal(fromSettings.palette.background, defaults.palette.background);
assert.equal(fromSettings.radius, 24, "radius is clamped to 24");
assert.equal(fromSettings.font, "vazirmatn", "unknown font falls back");
assert.equal(fromSettings.logo_url, "", "non-http logo is rejected");

// sanitizeTheme bounds and hex normalization.
const sanitized = lib.sanitizeTheme({
  mode: "nope",
  radius: -5,
  palette: { primary: "#ABC", accent: "red" },
  logo_url: "https://example.com/logo.png",
  show_back: false,
  welcome_title: { fa: "سلام", en: "Hello", de: "Hallo", fr: 5 },
  unknown: true,
});
assert.equal(sanitized.mode, "standard");
assert.equal(sanitized.radius, 0);
assert.equal(sanitized.palette.primary, "#aabbcc");
assert.equal(sanitized.palette.accent, defaults.palette.accent);
assert.equal(sanitized.logo_url, "https://example.com/logo.png");
assert.equal(sanitized.show_back, false);
assert.deepEqual(sanitized.welcome_title, { fa: "سلام", en: "Hello" });
assert.equal("unknown" in sanitized, false);
assert.equal(lib.isValidLogoUrl("http://example.com/a.png"), true);
assert.equal(lib.isValidLogoUrl("javascript:alert(1)"), false);

// CSS variable mapping.
const vars = lib.themeCssVars({
  ...defaults,
  palette: { primary: "#111111", background: "#ffffff", accent: "#222222", text: "#333333" },
  radius: 12,
  spacing: "compact",
  font: "serif",
});
assert.equal(vars["--pn-primary"], "#111111");
assert.equal(vars["--pn-bg"], "#ffffff");
assert.equal(vars["--pn-accent"], "#222222");
assert.equal(vars["--pn-text"], "#333333");
assert.equal(vars["--pn-radius"], "12px");
assert.equal(vars["--pn-font"], "Georgia, serif");
assert.ok(vars["--pn-gap"].length > 0);
const systemVars = lib.themeCssVars({ ...defaults, font: "system", spacing: "spacious" });
assert.equal(systemVars["--pn-font"], "system-ui, sans-serif");
assert.notEqual(systemVars["--pn-gap"], vars["--pn-gap"]);
const vazir = lib.themeCssVars(defaults);
assert.ok(vazir["--pn-font"].startsWith("Vazirmatn"));
assert.equal(lib.themeCssVars({ ...defaults, palette: { ...defaults.palette, primary: "evil" } })["--pn-primary"], "#623371");

// Contrast warnings.
const warnings = lib.checkThemeContrast({ ...defaults, palette: { primary: "#623371", background: "#ffffff", accent: "#2f7d6d", text: "#322138" } });
assert.equal(warnings.some((w) => w.key === "textBackground"), false);
const bad = lib.checkThemeContrast({ ...defaults, palette: { primary: "#f5f5f5", background: "#ffffff", accent: "#f0f0f0", text: "#eeeeee" } });
assert.ok(bad.some((w) => w.key === "textBackground"));
assert.ok(bad.some((w) => w.key === "onPrimary"));

// Localized theme text fallback order.
assert.equal(lib.themeText({ fa: "سلام", en: "Hello" }, "en"), "Hello");
assert.equal(lib.themeText({ fa: "سلام" }, "fr"), "سلام");
assert.equal(lib.themeText({ fr: "Bonjour" }, "en"), "Bonjour");
assert.equal(lib.themeText({}, "en"), "");

console.log("Passed theme contrast, sanitize and CSS variable checks");
