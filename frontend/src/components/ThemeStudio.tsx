import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient, ApiError, SURVEY_API } from "../services/api";
import { Survey } from "../types/survey";
import {
  DEFAULT_THEME,
  Theme,
  ThemeFont,
  ThemeLocale,
  ThemeMode,
  ThemeSpacing,
  checkThemeContrast,
  isHexColor,
  isValidLogoUrl,
  sanitizeTheme,
  themeCssVars,
  themeFromSettings,
} from "../lib/theme";
import styles from "./ThemeStudio.module.css";

const COLOR_FIELDS: { key: "primary" | "background" | "accent" | "text"; label: string }[] = [
  { key: "primary", label: "primary" },
  { key: "background", label: "background" },
  { key: "accent", label: "accent" },
  { key: "text", label: "text" },
];
const MODES: ThemeMode[] = ["standard", "one_question", "compact"];
const FONTS: ThemeFont[] = ["vazirmatn", "system", "serif"];
const SPACINGS: ThemeSpacing[] = ["compact", "comfortable", "spacious"];
const LOCALES: ThemeLocale[] = ["fa", "en", "fr"];
const TEXT_FIELDS = [
  { key: "welcome_title", label: "welcomeTitle" },
  { key: "welcome_text", label: "welcomeText" },
  { key: "completion_title", label: "completionTitle" },
  { key: "completion_text", label: "completionText" },
] as const;

export default function ThemeStudio({
  survey,
  onSurvey,
  disabled = false,
}: {
  survey: Survey;
  onSurvey: (next: Survey) => void;
  disabled?: boolean;
}) {
  const { t } = useTranslation("survey");
  const [theme, setTheme] = useState<Theme>(() => themeFromSettings(survey.settings));
  const [hexDraft, setHexDraft] = useState<Record<string, string>>({});
  const [logoDraft, setLogoDraft] = useState(theme.logo_url);
  const [localeTab, setLocaleTab] = useState<ThemeLocale>("fa");
  const [viewport, setViewport] = useState<"desktop" | "mobile">("desktop");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    setTheme(themeFromSettings(survey.settings));
    setLogoDraft(themeFromSettings(survey.settings).logo_url);
    setHexDraft({});
  }, [survey.id, survey.revision, survey.settings]);

  const vars = useMemo(() => themeCssVars(theme), [theme]);
  const warnings = useMemo(() => checkThemeContrast(theme), [theme]);
  const logoValid = !logoDraft.trim() || isValidLogoUrl(logoDraft);
  const safeLogo = isValidLogoUrl(theme.logo_url) ? theme.logo_url : "";

  const update = (patch: Partial<Theme>) => {
    setTheme((current) => sanitizeTheme({ ...current, ...patch }));
    setStatus("");
  };

  const setColor = (key: keyof Theme["palette"], value: string) => {
    setHexDraft((draft) => ({ ...draft, [key]: value }));
    if (isHexColor(value)) {
      update({ palette: { ...theme.palette, [key]: value } });
    }
  };

  const setLocalized = (key: (typeof TEXT_FIELDS)[number]["key"], value: string) => {
    const next = { ...theme[key], [localeTab]: value };
    if (!value.trim()) delete next[localeTab];
    update({ [key]: next } as Partial<Theme>);
  };

  const commitLogo = () => {
    const trimmed = logoDraft.trim();
    if (trimmed && !isValidLogoUrl(trimmed)) return;
    update({ logo_url: trimmed });
  };

  const save = async () => {
    if (disabled || busy) return;
    setBusy(true);
    setError("");
    setStatus("");
    const clean = sanitizeTheme(theme);
    try {
      const updated = await apiClient.patch<Survey>(
        `${SURVEY_API}/surveys/${survey.id}/`,
        { settings: { ...survey.settings, theme: clean } },
        { "If-Match": `"${survey.revision}"` },
      );
      onSurvey(updated);
      setStatus(t("themeStudio.saved"));
    } catch (e) {
      if (e instanceof ApiError && e.status === 412) setError(t("themeStudio.saveFailed"));
      else setError(t("themeStudio.saveFailed"));
    } finally {
      setBusy(false);
    }
  };

  const reset = () => {
    setTheme(DEFAULT_THEME);
    setLogoDraft("");
    setHexDraft({});
    setStatus("");
    setError("");
  };

  const contrastLabel: Record<string, string> = {
    textBackground: t("themeStudio.contrastTextBg"),
    onPrimary: t("themeStudio.contrastOnPrimary"),
    primaryBackground: t("themeStudio.contrastPrimaryBg"),
    accentBackground: t("themeStudio.contrastAccentBg"),
  };

  return (
    <div className={styles.panel}>
      <h3>{t("themeStudio.title")}</h3>
      <p className={styles.intro}>{t("themeStudio.intro")}</p>

      <div className={styles.grid}>
        <label className={styles.field}>
          {t("themeStudio.mode")}
          <select
            value={theme.mode}
            disabled={disabled}
            onChange={(e) => update({ mode: e.target.value as ThemeMode })}
          >
            {MODES.map((mode) => (
              <option key={mode} value={mode}>{t(`themeStudio.mode_${mode}`)}</option>
            ))}
          </select>
        </label>
        <label className={styles.field}>
          {t("themeStudio.font")}
          <select
            value={theme.font}
            disabled={disabled}
            onChange={(e) => update({ font: e.target.value as ThemeFont })}
          >
            {FONTS.map((font) => (
              <option key={font} value={font}>{t(`themeStudio.font_${font}`)}</option>
            ))}
          </select>
        </label>
        <label className={styles.field}>
          {t("themeStudio.spacing")}
          <select
            value={theme.spacing}
            disabled={disabled}
            onChange={(e) => update({ spacing: e.target.value as ThemeSpacing })}
          >
            {SPACINGS.map((spacing) => (
              <option key={spacing} value={spacing}>{t(`themeStudio.spacing_${spacing}`)}</option>
            ))}
          </select>
        </label>
        <label className={styles.field}>
          {t("themeStudio.radius")}: {theme.radius}px
          <input
            type="range"
            min={0}
            max={24}
            value={theme.radius}
            disabled={disabled}
            onChange={(e) => update({ radius: Number(e.target.value) })}
          />
        </label>
      </div>

      <div className={styles.grid}>
        {COLOR_FIELDS.map(({ key, label }) => {
          const draft = hexDraft[key] ?? theme.palette[key];
          const valid = isHexColor(draft);
          return (
            <div key={key} className={styles.field}>
              <span>{t(`themeStudio.${label}`)}</span>
              <div className={styles.colorRow}>
                <input
                  type="color"
                  aria-label={t(`themeStudio.${label}`)}
                  value={theme.palette[key]}
                  disabled={disabled}
                  onChange={(e) => setColor(key, e.target.value)}
                />
                <input
                  type="text"
                  dir="ltr"
                  value={draft}
                  disabled={disabled}
                  aria-invalid={!valid}
                  onChange={(e) => setColor(key, e.target.value)}
                />
              </div>
              {!valid && <span className={styles.invalid}>{t("themeStudio.invalidHex")}</span>}
            </div>
          );
        })}
      </div>

      <div className={styles.grid}>
        <label className={styles.field}>
          {t("themeStudio.logoUrl")}
          <input
            type="url"
            dir="ltr"
            placeholder="https://"
            value={logoDraft}
            disabled={disabled}
            aria-invalid={!logoValid}
            onChange={(e) => setLogoDraft(e.target.value)}
            onBlur={commitLogo}
          />
          {!logoValid && <span className={styles.invalid}>{t("themeStudio.invalidUrl")}</span>}
        </label>
        <label className={`${styles.field} flex items-center gap-2 self-end`}>
          <input
            type="checkbox"
            checked={theme.show_progress}
            disabled={disabled}
            onChange={(e) => update({ show_progress: e.target.checked })}
          />
          {t("themeStudio.showProgress")}
        </label>
        <label className={`${styles.field} flex items-center gap-2 self-end`}>
          <input
            type="checkbox"
            checked={theme.show_back}
            disabled={disabled}
            onChange={(e) => update({ show_back: e.target.checked })}
          />
          {t("themeStudio.showBack")}
        </label>
      </div>

      <div>
        <div className={styles.tabs} role="tablist">
          {LOCALES.map((locale) => (
            <button
              key={locale}
              type="button"
              role="tab"
              aria-selected={localeTab === locale}
              onClick={() => setLocaleTab(locale)}
            >
              {t(`themeStudio.locale_${locale}`)}
            </button>
          ))}
        </div>
        <div className={styles.textGrid} role="tabpanel">
          {TEXT_FIELDS.map(({ key, label }) => (
            <label key={key} className={styles.field}>
              {t(`themeStudio.${label}`)}
              {key.endsWith("_text") ? (
                <textarea
                  rows={2}
                  maxLength={500}
                  disabled={disabled}
                  value={theme[key][localeTab] || ""}
                  onChange={(e) => setLocalized(key, e.target.value)}
                />
              ) : (
                <input
                  type="text"
                  maxLength={500}
                  disabled={disabled}
                  value={theme[key][localeTab] || ""}
                  onChange={(e) => setLocalized(key, e.target.value)}
                />
              )}
            </label>
          ))}
        </div>
      </div>

      {warnings.length ? (
        <div className={styles.warnings} role="alert">
          <strong>{t("themeStudio.contrastWarnings")}</strong>
          {warnings.map((warning) => (
            <span key={warning.key}>
              {contrastLabel[warning.key] || warning.key}: {t("themeStudio.contrastRatio", {
                ratio: warning.ratio.toFixed(2),
                minimum: warning.minimum.toFixed(1),
              })}
            </span>
          ))}
        </div>
      ) : (
        <p className={styles.warningsOk}>{t("themeStudio.contrastOk")}</p>
      )}

      <div>
        <div className={styles.previewBar}>
          <strong>{t("themeStudio.preview")}</strong>
          <button type="button" aria-pressed={viewport === "desktop"} onClick={() => setViewport("desktop")}>
            {t("themeStudio.previewDesktop")}
          </button>
          <button type="button" aria-pressed={viewport === "mobile"} onClick={() => setViewport("mobile")}>
            {t("themeStudio.previewMobile")}
          </button>
        </div>
        <div className={styles.previewStage}>
          <div className={viewport === "desktop" ? styles.previewDesktop : styles.previewMobile}>
            <div className={styles.previewRoot} style={vars}>
              {safeLogo && <img src={safeLogo} alt="" className={styles.previewLogo} />}
              <div className={styles.previewQuestion}>{t("themeStudio.previewQuestion")}</div>
              <div className={styles.previewOption} data-selected="true">A</div>
              <div className={styles.previewOption}>B</div>
              <button type="button" className={styles.previewButton}>{t("themeStudio.previewNext")}</button>
            </div>
          </div>
        </div>
      </div>

      <div className={styles.actions}>
        <button type="button" className={styles.save} disabled={disabled || busy} onClick={() => void save()}>
          {busy ? t("themeStudio.saving") : t("themeStudio.save")}
        </button>
        <button type="button" className={styles.reset} disabled={disabled || busy} onClick={reset}>
          {t("themeStudio.reset")}
        </button>
        {status && <span role="status" className={styles.status}>{status}</span>}
        {error && <span role="alert" className={styles.invalid}>{error}</span>}
      </div>
    </div>
  );
}
