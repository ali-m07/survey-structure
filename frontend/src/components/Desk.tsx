import Link from "next/link";
import { ReactNode, useState, useEffect } from "react";
import { useLocale } from "../i18n/LocaleProvider";
import { apiClient, SURVEY_API, ApiError } from "../services/api";
import css from "./Desk.module.css";

export function useDesk() {
  const { locale } = useLocale();
  const t = (fa: string, en: string, fr: string) =>
    locale === "fa" ? fa : locale === "fr" ? fr : en;
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  async function run(work: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError(
        e instanceof ApiError && e.status === 409
          ? t(
              "اطلاعات تغییر کرده است. دوباره بارگیری کنید.",
              "Reload to see changes.",
              "Actualisez pour voir les modifications.",
            )
          : t(
              "عملیات انجام نشد. ورودی‌ها، اتصال و دسترسی را بررسی کنید.",
              "Check inputs, connection and permissions.",
              "Vérifiez les données, la connexion et les droits.",
            ),
      );
    } finally {
      setBusy(false);
    }
  }
  return { t, busy, error, run };
}
export function Desk({
  title,
  children,
  busy,
  error,
  publicPage,
}: {
  title: string;
  children: ReactNode;
  busy: boolean;
  error: string;
  publicPage?: boolean;
}) {
  const { locale, direction } = useLocale();
  return (
    <main dir={direction} lang={locale} className={css.desk}>
      {!publicPage && (
        <Link href="/workspace">
          {locale === "fa"
            ? "فضای کاری"
            : locale === "fr"
              ? "Espace de travail"
              : "Workspace"}
        </Link>
      )}
      <h1>{title}</h1>
      {error && <p role="alert">{error}</p>}
      <fieldset disabled={busy} aria-busy={busy}>
        {children}
      </fieldset>
    </main>
  );
}
export function SurveyChoice({
  value,
  change,
}: {
  value: string;
  change: (id: string) => void;
}) {
  const [list, setList] = useState<{ id: number; title: string }[]>([]);
  const [failed, fail] = useState(false);
  const { t } = useDesk();
  useEffect(() => {
    let alive = true;
    apiClient
      .get<typeof list | { results: typeof list }>(SURVEY_API + "/surveys/")
      .then((x) => {
        if (alive) setList(Array.isArray(x) ? x : x.results);
      })
      .catch(() => fail(true));
    return () => {
      alive = false;
    };
  }, []);
  return (
    <label>
      {t("پرسشنامه", "Survey", "Questionnaire")}
      <select required value={value} onChange={(e) => change(e.target.value)}>
        <option value="">
          {failed ? t("خطای دریافت", "Load failed", "Échec") : "—"}
        </option>
        {list.map((x) => (
          <option key={x.id} value={x.id}>
            {x.title}
          </option>
        ))}
      </select>
    </label>
  );
}
