import Link from "next/link";
import { useTranslation } from "react-i18next";
import { useLocale } from "../i18n/LocaleProvider";
import styles from "./SurveyTabs.module.css";

type Tab = "edit" | "exam" | "publish" | "invitations" | "report" | "responses" | "history";

export default function SurveyTabs({ id, current, canEdit, navigate }: {
  id: string | number;
  current: Tab;
  canEdit: boolean;
  navigate?: (url: string) => void;
}) {
  const { t } = useTranslation("app");
  const { locale } = useLocale();
  const base = "/surveys/" + id;
  const tabs: [Tab, string, string][] = [
    ["edit", { fa: "ساخت", en: "Build", fr: "Créer" }[locale], base + "/edit"],
    ["exam", { fa: "آزمون", en: "Exam", fr: "Examen" }[locale], "/exams?survey=" + id],
    ["publish", t("manage.publish"), base + "?view=publish"],
    ["invitations", { fa: "لینک‌های اختصاصی", en: "Personal links", fr: "Liens individuels" }[locale], base + "?view=invitations"],
    ["report", t("manage.analytics"), base + "?view=report"],
    ["responses", t("explorer.tabs.responses"), base + "?view=responses"],
    ["history", t("manage.history"), base + "?view=history"],
  ];
  return (
    <div className={styles.tabs} role="navigation" aria-label={t("nav.surveys")}>
      <Link href="/surveys" onClick={event => {
        if (navigate && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
          event.preventDefault();
          navigate("/surveys");
        }
      }}>{t("nav.surveys")}</Link>
      {tabs.slice(canEdit ? 0 : 4).map(([key, label, url]) => (
        <Link key={key} href={url} aria-current={key === current ? "page" : undefined}
          onClick={event => {
            if (navigate && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
              event.preventDefault();
              navigate(url);
            }
          }}>{label}</Link>
      ))}
    </div>
  );
}
