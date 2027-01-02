import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { languages, useLocale } from "../i18n/LocaleProvider";
import { themeCssVars, themeFromSettings, themeText, type Theme, type ThemeLocale } from "../lib/theme";
import { surveyForLocale } from "../lib/surveyLocalization";
import { registerSave } from "../services/autosave";
import type { Survey } from "../types/survey";
import styles from "./SurveyRunner.module.css";

type Draft = {
  welcome: boolean;
  theme: Pick<Theme, "welcome_title" | "welcome_text" | "completion_title" | "completion_text">;
};

function screenValues(survey: Survey): Draft {
  const { welcome_title, welcome_text, completion_title, completion_text } = themeFromSettings(survey.settings);
  return { welcome: survey.settings?.welcome === true, theme: { welcome_title, welcome_text, completion_title, completion_text } };
}

export default function SurveyScreens({ survey, save, saveAll }: {
  survey: Survey;
  save: (draft: Draft) => Promise<void>;
  saveAll: () => void;
}) {
  const { t } = useTranslation("survey");
  const { locale } = useLocale();
  const text = (fa: string, en: string, fr: string) => ({ fa, en, fr })[locale];
  const [language, setLanguage] = useState<ThemeLocale>(survey.settings?.language || "fa");
  const [screen, setScreen] = useState<"welcome" | "completion">("welcome");
  const [draft, setDraft] = useState(() => screenValues(survey));
  const pending = useRef<Draft>();
  const saveRef = useRef(save);
  saveRef.current = save;
  useEffect(() => {
    if (!pending.current) setDraft(screenValues(survey));
  }, [survey]);
  useEffect(() => registerSave(async () => {
    const current = pending.current;
    if (!current) return;
    await saveRef.current(current);
    if (pending.current === current) pending.current = undefined;
  }), []);

  function update(next: Draft) {
    pending.current = next;
    setDraft(next);
  }
  const titleKey = screen === "welcome" ? "welcome_title" : "completion_title";
  const bodyKey = screen === "welcome" ? "welcome_text" : "completion_text";
  const localized = surveyForLocale(survey, language);
  const title = screen === "welcome" ? localized.title : t("submitted", { lng: language });
  const body = screen === "welcome" ? localized.description : t("thanks", { lng: language });
  const theme = { ...themeFromSettings(survey.settings), ...draft.theme };
  const displayTitle = themeText(draft.theme[titleKey], language) || title;
  const displayBody = themeText(draft.theme[bodyKey], language) || body;

  function change(key: typeof titleKey | typeof bodyKey, value: string) {
    const field = { ...draft.theme[key], [language]: value };
    if (!value.trim()) delete field[language];
    update({ ...draft, theme: { ...draft.theme, [key]: field } });
  }

  return (
    <details className={styles.screenEditor}>
      <summary>{text("صفحهٔ شروع و پایان", "Start and end screens", "Écrans de début et de fin")}</summary>
      <div className={styles.screenToolbar}>
        <button type="button" aria-pressed={screen === "welcome"} onClick={() => setScreen("welcome")}>
          {text("شروع", "Start", "Début")}
        </button>
        <button type="button" aria-pressed={screen === "completion"} onClick={() => setScreen("completion")}>
          {text("پایان", "End", "Fin")}
        </button>
        <label>{t("language")} <select value={language} onChange={event => setLanguage(event.target.value as ThemeLocale)}>
          {languages.map(lang => <option key={lang.code} value={lang.code}>{lang.label}</option>)}
        </select></label>
      </div>
      <div className={styles.screenGrid}>
        <div className={styles.screenFields}>
          {screen === "welcome" && <label className={styles.screenToggle}>
            <input type="checkbox" checked={draft.welcome} onChange={event => update({ ...draft, welcome: event.target.checked })} />
            {text("نمایش صفحهٔ شروع", "Show start screen", "Afficher l’écran de début")}
          </label>}
          <label>{t(screen === "welcome" ? "themeStudio.welcomeTitle" : "themeStudio.completionTitle")}
            <input dir="auto" maxLength={500} placeholder={title} value={draft.theme[titleKey][language] || ""}
              onChange={event => change(titleKey, event.target.value)} />
          </label>
          <label>{t(screen === "welcome" ? "themeStudio.welcomeText" : "themeStudio.completionText")}
            <textarea dir="auto" rows={4} maxLength={500} placeholder={body} value={draft.theme[bodyKey][language] || ""}
              onChange={event => change(bodyKey, event.target.value)} />
          </label>
          <button type="button" className={styles.screenSave} onClick={saveAll}>{t("saveAll")}</button>
        </div>
        <div className={styles.screenSample} style={themeCssVars(theme)} dir={language === "fa" ? "rtl" : "ltr"} lang={language}>
          {theme.logo_url && <img className={styles.logo} src={theme.logo_url} alt="" />}
          <strong>{displayTitle}</strong>
          <p>{displayBody}</p>
          {screen === "welcome" && <span className={styles.primary}>{t("startSurvey", { lng: language })}</span>}
        </div>
      </div>
    </details>
  );
}
