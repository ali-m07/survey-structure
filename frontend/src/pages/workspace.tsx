import SpacePanel, { canEditSpace, useSpaces } from "../components/SpacePanel";
import Head from "next/head";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useRouter } from "next/router";
import LanguageSwitcher from "../components/LanguageSwitcher";
import { useLocale } from "../i18n/LocaleProvider";
import { useAuth } from "../hooks/useAuth";
import { apiClient, SURVEY_API } from "../services/api";
import type { Survey } from "../types/survey";
import styles from "../styles/Workspace.module.css";

function Icon({ name }: { name: "home" | "surveys" | "insights" | "templates" | "team" | "evaluations" | "plus" | "spark" | "arrow" }) {
  const paths: Record<typeof name, string> = {
    home: "M3 10.5 12 3l9 7.5M5 9v11h14V9M9 20v-6h6v6",
    surveys: "M7 3h10v18H7zM10 7h4M10 11h4M10 15h4",
    insights: "M4 19V5m0 14h17M8 16v-4m5 4V8m5 8v-7",
    templates: "M4 4h7v7H4zM14 4h6v7h-6zM4 14h7v6H4zM14 14h6v6h-6z",
    team: "M16 20v-1.5a4.5 4.5 0 0 0-4.5-4.5h-3A4.5 4.5 0 0 0 4 18.5V20m6-10a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7Zm5-6.5a3.5 3.5 0 0 1 0 6.8m2 3.2a4.5 4.5 0 0 1 3 4.3V20",
    evaluations: "M12 3a9 9 0 1 1-8 5m0-5v5h5m-1 4 3 3 5-6",
    plus: "M12 5v14M5 12h14",
    spark: "m12 3 1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3Zm7 12 .9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15Z",
    arrow: "M5 12h14m-6-6 6 6-6 6",
  };
  return <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d={paths[name]} /></svg>;
}

export default function Workspace() {
  const { t } = useTranslation("app");
  const { locale, direction } = useLocale();
  const auth = useAuth();
  const router = useRouter();
  const [surveys, setSurveys] = useState<Survey[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    if (auth.loading) return;
    if (!auth.authenticated) {
      void router.replace("/login");
      return;
    }
    let active = true;
    setLoading(true);
    apiClient.get<Survey[] | { results: Survey[] }>(`${SURVEY_API}/surveys/`)
      .then((data) => {
        if (active) setSurveys(Array.isArray(data) ? data : data.results);
      })
      .catch(() => {
        if (active) setError(t("common.error"));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [auth.loading, auth.authenticated, auth.tenant, router, t]);

  const { spaces, reloadSpaces, spacesFailed } = useSpaces();
  const [selected, setSelected] = useState("all");
  const visible = useMemo(() => selected === "all" ? surveys :
    surveys.filter(item => String(item.space ?? "none") === selected), [surveys, selected]);
  const gallery = selected === "all" ? "/surveys" : "/surveys?space=" + selected;
  const create = gallery + (selected === "all" ? "?" : "&") + "new=";
  const stats = useMemo(() => ({
    total: visible.length,
    active: visible.filter((survey) => survey.status === "active").length,
    responses: visible.reduce((sum, survey) => sum + (survey.submission_count || 0), 0),
  }), [visible]);

  const label = (fa:string,en:string,fr:string) => locale==="fa"?fa:locale==="fr"?fr:en;
  const [expanded, setExpanded] = useState(false);
  const destinations = [
    { href: "/workspace", label: t("workspace.dashboard"), icon: "home" as const, active: true },
    { href: "/surveys", label: t("nav.surveys"), icon: "surveys" as const },
    { href: "/evaluations", label: t("evaluation.title"), icon: "evaluations" as const },
    { href: "/analytics", label: t("workspace.insights"), icon: "insights" as const },
    { href: "/templates", label: t("workspace.library"), icon: "templates" as const },
    { href: "/field", label: label("گردآوری آفلاین", "Offline collection", "Collecte hors ligne"), icon: "surveys" as const },
    { href: "/operations", label: label("کارتابل", "Cases", "Dossiers"), icon: "templates" as const },
    { href: "/exams", label: label("آزمون‌ها", "Exams", "Examens"), icon: "evaluations" as const },
    { href: "/studies", label: label("مطالعات", "Studies", "Études"), icon: "insights" as const },
    ...(auth.isAdmin ? [{ href: "/ownership", label: label("انتقال مالکیت", "Ownership", "Propriété"), icon: "team" as const }] : []),
    ...(auth.isAdmin ? [{ href: "/panel", label: label("پنل پژوهش", "Research panel", "Panel de recherche"), icon: "team" as const }] : []),
    ...(auth.isAdmin ? [{ href: "/billing", label: label("صورتحساب", "Billing", "Facturation"), icon: "surveys" as const }] : []),
    ...(auth.isAdmin ? [{ href: "/team", label: t("workspace.members"), icon: "team" as const }] : []),
    ...(auth.isAdmin ? [{ href: "/directory", label: t("directory.title"), icon: "team" as const }] : []),
  ];

  return (
    <>
      <Head><title>{t("workspace.title")}</title></Head>
      <main className={styles.shell} dir={direction} lang={locale}>
        <aside className={styles.sidebar}>
          <Link href="/workspace" className={styles.brand} aria-label={t("brand")}>
            <span className={styles.brandMark}>P</span>
            <span>{t("brand")}<small>PORSNAMA</small></span>
          </Link>
          <div className={styles.workspacePicker}>
            <label htmlFor="workspace-tenant">{t("spacePanel.organization")}</label>
            <select id="workspace-tenant" value={auth.tenant || ""} onChange={(event) => auth.switchTenant(event.target.value)} disabled={auth.loading || !auth.memberships.length}>
              {auth.memberships.map((membership) => <option key={membership.tenant_id} value={membership.tenant_id}>{membership.tenant_id}</option>)}
            </select>
          </div>
          <nav className={styles.nav} aria-label={t("workspace.tools")}>
            {destinations.slice(0, 5).map((item) => (
              <Link key={item.href} href={item.href} className={item.active ? styles.navActive : undefined} aria-current={item.active ? "page" : undefined}>
                <Icon name={item.icon} /><span>{item.label}</span>
              </Link>
            ))}
            <button className={styles.more} aria-expanded={expanded} aria-controls="workspace-extra" onClick={() => setExpanded(!expanded)}>
              {label("ابزارهای بیشتر", "More tools", "Autres outils")} <span aria-hidden="true">{expanded ? "−" : "+"}</span>
            </button>
            <div id="workspace-extra" hidden={!expanded}>
              {destinations.slice(5).map(item => (
                <Link key={item.href} href={item.href}><Icon name={item.icon} /><span>{item.label}</span></Link>
              ))}
            </div>
          </nav>
          <div className={styles.sidebarBottom}>
            <div className={styles.userCard}>
              <span className={styles.avatar}>{(auth.user?.username || "?").slice(0, 1).toLocaleUpperCase(locale)}</span>
              <span className={styles.userInfo}><strong>{auth.user?.username || t("workspace.account")}</strong><small>{t(auth.role ? `roles.${auth.role}` : "roles.none")}</small></span>
            </div>
            <button type="button" className={styles.logout} onClick={() => void auth.logout()}>{t("nav.logout")}</button>
          </div>
        </aside>

        <div className={styles.main}>
          <header className={styles.topbar}>
            <span className={styles.breadcrumb}>{t("workspace.dashboard")}</span>
            <LanguageSwitcher />
          </header>
          <section className={styles.welcome}>
            <div>
              <p className={styles.eyebrow}>{t("workspace.welcomeEyebrow")}</p>
              <h1>{t("workspace.greeting", { name: auth.user?.username || "" })}</h1>
              <p>{t("workspace.description")}</p>
            </div>
            {canEditSpace(auth.canEdit, spaces, selected) && <div className={styles.actions}>
              <Link className={styles.aiButton} href={create + "ai"}><Icon name="spark" />{t("workspace.createWithAi")}</Link>
              <Link className={styles.createButton} href={create + "1"}><Icon name="plus" />{t("workspace.createSurvey")}</Link>
            </div>}
          </section>

          <SpacePanel spaces={spaces} reloadSpaces={reloadSpaces} failed={spacesFailed}
            selected={selected} onSelect={setSelected} surveys={surveys} />
          <section className={styles.stats} aria-label={t("workspace.stats")} aria-busy={loading}>
            <article><span>{t("workspace.totalSurveys")}</span><strong>{loading ? "—" : stats.total}</strong><small>{t("workspace.totalSurveysHint")}</small></article>
            <article><span>{t("workspace.activeSurveys")}</span><strong>{loading ? "—" : stats.active}</strong><small>{t("workspace.activeSurveysHint")}</small></article>
            <article><span>{t("workspace.responses")}</span><strong>{loading ? "—" : stats.responses.toLocaleString(locale)}</strong><small>{t("workspace.responsesHint")}</small></article>
          </section>

          <section className={styles.recent}>
            <div className={styles.sectionHeading}>
              <div><p className={styles.eyebrow}>{t("workspace.overview")}</p><h2>{t("workspace.recentSurveys")}</h2></div>
              <Link href={gallery}>{t("workspace.viewAll")}<Icon name="arrow" /></Link>
            </div>
            {error && <p className={styles.error} role="alert">{error}</p>}
            {loading ? <div className={styles.loading} role="status">{t("common.loading")}</div> : visible.length ? (
              <div className={styles.surveyList}>
                {[...visible].sort((a, b) => b.id - a.id).slice(0, 5).map((survey) => (
                  <Link href={`/surveys/${survey.id}`} className={styles.surveyRow} key={survey.id}>
                    <span className={styles.surveyIcon}><Icon name="surveys" /></span>
                    <span className={styles.surveyInfo}><strong>{survey.title}</strong><small>{survey.description || t("workspace.noDescription")}</small></span>
                    <span className={`${styles.status} ${survey.status === "active" ? styles.statusActive : ""}`}>{t(`status.${survey.status}`, { defaultValue: survey.status })}</span>
                    <span className={styles.responseCount}>{t("workspace.responseCount", { count: survey.submission_count || 0 })}</span>
                    <Icon name="arrow" />
                  </Link>
                ))}
              </div>
            ) : <div className={styles.empty}><span className={styles.emptyIcon}><Icon name="surveys" /></span><h3>{t("workspace.emptyTitle")}</h3><p>{t("workspace.emptyDescription")}</p>{canEditSpace(auth.canEdit, spaces, selected) && <Link href={create + "1"} className={styles.createButton}><Icon name="plus" />{t("workspace.createSurvey")}</Link>}</div>}
          </section>
          <footer className={styles.footer}><span>{t("workspace.tagline")}</span><div><Link href="/product">{t("nav.product")}</Link><Link href="/about">{t("nav.about")}</Link></div></footer>
        </div>
      </main>
    </>
  );
}
