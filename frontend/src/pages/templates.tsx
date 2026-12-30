import Head from "next/head";
import Link from "next/link";
import { useRouter } from "next/router";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import QuestionContent from "../components/QuestionContent";
import styles from "../components/QuestionBankPage.module.css";
import { useLocale } from "../i18n/LocaleProvider";
import { useAuth } from "../hooks/useAuth";
import { useSurveys } from "../hooks/useSurvey";
import { apiClient, SURVEY_API } from "../services/api";
import {
  archiveBankItem,
  createBankItem,
  galleryToBankPayload,
  getGallery,
  listBank,
  toggleBankFavorite,
  type BankCategory,
  type BankLanguage,
  type BankQuestion,
  type GallerySet,
  type QuestionBankItem,
} from "../lib/questionBank";

const CATEGORIES: BankCategory[] = ["feedback", "satisfaction", "events", "research", "custom"];
const LANGUAGES: BankLanguage[] = ["fa", "en", "fr"];
const QUESTION_TYPES = [
  "text",
  "single_choice",
  "multiple_choice",
  "rating",
  "scale",
  "matrix",
  "ranking",
  "date",
  "number",
  "email",
  "boolean",
  "nps",
];
const PAGE_SIZE = 20;

function QuestionPreview({ questions }: { questions: BankQuestion[] }) {
  const { t } = useTranslation("app");
  const { t: typeT } = useTranslation("survey");
  if (!questions?.length) return <p>{t("bank.noQuestions")}</p>;
  return (
    <ol className={styles.previewList}>
      {questions.map((question, index) => (
        <li key={index}>
          <div className={styles.previewText}>
            <QuestionContent
              text={question.question_text}
              html={question.question_html || undefined}
            />
          </div>
          <span className={styles.previewMeta}>
            {typeT(`type_${question.question_type}`, { defaultValue: question.question_type })}
            {question.is_required ? ` · ${t("bank.required")}` : ""}
          </span>
          {!!question.options?.length && (
            <ul className={styles.previewOptions}>
              {question.options.map((option) => (
                <li key={option}>{option}</li>
              ))}
            </ul>
          )}
          {Array.isArray(question.validation_rules?.rows) && (
            <p className={styles.previewMeta}>
              {t("bank.rows")}: {(question.validation_rules.rows as string[]).join(" · ")}
            </p>
          )}
        </li>
      ))}
    </ol>
  );
}

export default function Templates() {
  const { t } = useTranslation("app");
  const { t: typeT } = useTranslation("survey");
  const { locale, direction } = useLocale();
  const auth = useAuth();
  const router = useRouter();
  const { surveys } = useSurveys();

  const [templates, setTemplates] = useState<{ id: number; name: string; created_at: string }[]>([]);
  const [sets, setSets] = useState<GallerySet[]>([]);
  const [items, setItems] = useState<QuestionBankItem[]>([]);
  const [count, setCount] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("");
  const [language, setLanguage] = useState("");
  const [type, setType] = useState("");
  const [favoriteOnly, setFavoriteOnly] = useState(false);
  const [showArchived, setShowArchived] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const loadBank = useCallback(async () => {
    try {
      const data = await listBank({
        search,
        category: category || undefined,
        language: language || undefined,
        type: type || undefined,
        favorite: favoriteOnly,
        archived: showArchived,
        page,
      });
      setItems(data.results || []);
      setCount(data.count || 0);
      setError("");
    } catch {
      setError(t("bank.loadError"));
    }
  }, [search, category, language, type, favoriteOnly, showArchived, page, t]);

  useEffect(() => {
    if (auth.loading) return;
    if (!auth.authenticated) {
      router.replace("/login");
      return;
    }
    let active = true;
    setLoading(true);
    Promise.all([
      getGallery().catch(() => [] as GallerySet[]),
      apiClient
        .get<{ id: number; name: string; created_at: string }[]>(`${SURVEY_API}/templates/`)
        .catch(() => []),
      loadBank(),
    ])
      .then(([gallery, saved]) => {
        if (!active) return;
        setSets(gallery);
        setTemplates(saved || []);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [auth.loading, auth.authenticated, auth.tenant, loadBank, router]);

  const pages = Math.max(1, Math.ceil(count / PAGE_SIZE));
  const filtersActive = useMemo(
    () => Boolean(search || category || language || type || favoriteOnly || showArchived),
    [search, category, language, type, favoriteOnly, showArchived],
  );

  const saveGallery = async (set: GallerySet) => {
    setBusyId(`save-${set.key}`);
    setError("");
    setNotice("");
    try {
      const created = await createBankItem(galleryToBankPayload(set, set.language));
      setNotice(t("bank.savedToBank", { title: created.title }));
      await loadBank();
    } catch {
      setError(t("bank.saveError"));
    } finally {
      setBusyId(null);
    }
  };

  const favorite = async (item: QuestionBankItem) => {
    setBusyId(`fav-${item.id}`);
    setError("");
    try {
      const result = await toggleBankFavorite(item.id);
      setItems((current) =>
        current.map((row) => (row.id === item.id ? { ...row, favorite: result.favorite } : row)),
      );
    } catch {
      setError(t("bank.favoriteError"));
    } finally {
      setBusyId(null);
    }
  };

  const archive = async (item: QuestionBankItem) => {
    setBusyId(`archive-${item.id}`);
    setError("");
    setNotice("");
    try {
      await archiveBankItem(item.id);
      setNotice(t("bank.archived", { title: item.title }));
      await loadBank();
    } catch {
      setError(t("bank.archiveError"));
    } finally {
      setBusyId(null);
    }
  };

  const useTemplate = async (templateId: number) => {
    setError("");
    try {
      const survey = await apiClient.post<{ id: number }>(
        `${SURVEY_API}/templates/${templateId}/use/`,
        {},
      );
      await router.push(`/surveys/${survey.id}/edit`);
    } catch {
      setError(t("common.error"));
    }
  };

  return (
    <main dir={direction} lang={locale} className="min-h-screen bg-blue-50 p-8">
      <Head>
        <title>
          {t("templates.title")} | {t("brand")}
        </title>
      </Head>
      <div className="max-w-6xl mx-auto space-y-6">
        <Link href="/surveys">{t("nav.surveys")}</Link>
        <h1 className="text-3xl font-bold">{t("templates.title")}</h1>
        {error && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
        {notice && (
          <p role="status" className={styles.notice}>
            {notice}
          </p>
        )}
        {loading && <p role="status">{t("common.loading")}</p>}

        <section className={styles.section}>
          <h2 className="text-xl font-bold">{t("bank.galleryTitle")}</h2>
          <p className={styles.hint}>{t("bank.galleryHint")}</p>
          {!loading && !sets.length && !error && <p>{t("bank.galleryEmpty")}</p>}
          <div className={styles.grid}>
            {sets.map((set) => (
              <article key={set.key} className={styles.card}>
                <header className={styles.cardHead}>
                  <h3>{set.title}</h3>
                  <span className={styles.badge}>{t(`bank.category.${set.category}`)}</span>
                </header>
                <p>{set.description}</p>
                <p className={styles.meta}>
                  {t("bank.startingPoint")} ·{" "}
                  {t("bank.questionCount", { count: set.questions.length })}
                </p>
                <div className={styles.actions}>
                  <button
                    type="button"
                    className={styles.secondary}
                    aria-expanded={expanded === `g-${set.key}`}
                    onClick={() =>
                      setExpanded((current) =>
                        current === `g-${set.key}` ? null : `g-${set.key}`,
                      )
                    }
                  >
                    {t("bank.preview")}
                  </button>
                  {auth.canEdit && (
                    <button
                      type="button"
                      disabled={busyId === `save-${set.key}`}
                      onClick={() => void saveGallery(set)}
                    >
                      {busyId === `save-${set.key}` ? t("bank.saving") : t("bank.saveToBank")}
                    </button>
                  )}
                </div>
                {expanded === `g-${set.key}` && (
                  <div className={styles.preview}>
                    <QuestionPreview questions={set.questions} />
                  </div>
                )}
              </article>
            ))}
          </div>
        </section>

        <section className={styles.section}>
          <h2 className="text-xl font-bold">{t("bank.title")}</h2>
          <p className={styles.hint}>{t("bank.hint")}</p>
          <div className={styles.filters}>
            <input
              type="search"
              value={search}
              onChange={(event) => {
                setSearch(event.target.value);
                setPage(1);
              }}
              placeholder={t("bank.search")}
              aria-label={t("bank.search")}
            />
            <select
              aria-label={t("bank.categoryLabel")}
              value={category}
              onChange={(event) => {
                setCategory(event.target.value);
                setPage(1);
              }}
            >
              <option value="">{t("bank.allCategories")}</option>
              {CATEGORIES.map((value) => (
                <option key={value} value={value}>
                  {t(`bank.category.${value}`)}
                </option>
              ))}
            </select>
            <select
              aria-label={t("bank.languageLabel")}
              value={language}
              onChange={(event) => {
                setLanguage(event.target.value);
                setPage(1);
              }}
            >
              <option value="">{t("bank.allLanguages")}</option>
              {LANGUAGES.map((value) => (
                <option key={value} value={value}>
                  {value.toUpperCase()}
                </option>
              ))}
            </select>
            <select
              aria-label={t("bank.typeLabel")}
              value={type}
              onChange={(event) => {
                setType(event.target.value);
                setPage(1);
              }}
            >
              <option value="">{t("bank.allTypes")}</option>
              {QUESTION_TYPES.map((value) => (
                <option key={value} value={value}>
                  {typeT(`type_${value}`, { defaultValue: value })}
                </option>
              ))}
            </select>
            <label className={styles.check}>
              <input
                type="checkbox"
                checked={favoriteOnly}
                onChange={(event) => {
                  setFavoriteOnly(event.target.checked);
                  setPage(1);
                }}
              />
              {t("bank.favoritesOnly")}
            </label>
            <label className={styles.check}>
              <input
                type="checkbox"
                checked={showArchived}
                onChange={(event) => {
                  setShowArchived(event.target.checked);
                  setPage(1);
                }}
              />
              {t("bank.showArchived")}
            </label>
          </div>
          {!loading && !items.length && !error && (
            <p>{filtersActive ? t("bank.noMatches") : t("bank.empty")}</p>
          )}
          <div className={styles.grid}>
            {items.map((item) => (
              <article key={item.id} className={styles.card}>
                <header className={styles.cardHead}>
                  <h3>{item.title}</h3>
                  <span className={styles.badge}>{t(`bank.category.${item.category}`)}</span>
                </header>
                {item.description && <p>{item.description}</p>}
                <p className={styles.meta}>
                  {item.language.toUpperCase()} ·{" "}
                  {t("bank.questionCount", { count: item.questions.length })}
                  {item.question_types?.length
                    ? ` · ${item.question_types
                        .map((value) => typeT(`type_${value}`, { defaultValue: value }))
                        .join(", ")}`
                    : ""}
                  {item.version > 1 ? ` · v${item.version}` : ""}
                </p>
                {!!item.tags?.length && (
                  <ul className={styles.tags}>
                    {item.tags.map((tag) => (
                      <li key={tag}>{tag}</li>
                    ))}
                  </ul>
                )}
                <div className={styles.actions}>
                  <button
                    type="button"
                    className={styles.secondary}
                    aria-expanded={expanded === `i-${item.id}`}
                    onClick={() =>
                      setExpanded((current) =>
                        current === `i-${item.id}` ? null : `i-${item.id}`,
                      )
                    }
                  >
                    {t("bank.preview")}
                  </button>
                  {auth.canEdit && (
                    <>
                      <button
                        type="button"
                        className={styles.secondary}
                        disabled={busyId === `fav-${item.id}`}
                        aria-pressed={item.favorite}
                        onClick={() => void favorite(item)}
                      >
                        {item.favorite ? t("bank.unfavorite") : t("bank.favorite")}
                      </button>
                      {!item.archived && (
                        <button
                          type="button"
                          className={styles.secondary}
                          disabled={busyId === `archive-${item.id}`}
                          onClick={() => void archive(item)}
                        >
                          {t("bank.archive")}
                        </button>
                      )}
                    </>
                  )}
                </div>
                {expanded === `i-${item.id}` && (
                  <div className={styles.preview}>
                    <QuestionPreview questions={item.questions} />
                  </div>
                )}
              </article>
            ))}
          </div>
          {count > PAGE_SIZE && (
            <nav className={styles.pagination} aria-label={t("pagination.label")}>
              <button
                type="button"
                className={styles.secondary}
                disabled={page <= 1}
                onClick={() => setPage((value) => Math.max(1, value - 1))}
              >
                {t("pagination.previous")}
              </button>
              <span>{t("pagination.page", { current: page, total: pages })}</span>
              <button
                type="button"
                className={styles.secondary}
                disabled={page >= pages}
                onClick={() => setPage((value) => Math.min(pages, value + 1))}
              >
                {t("pagination.next")}
              </button>
            </nav>
          )}
        </section>

        <section className={styles.section}>
          <h2 className="text-xl font-bold">{t("templates.title")}</h2>
          <p className={styles.hint}>{t("templates.description")}</p>
          {auth.canEdit && (
            <form
              className="bg-white p-6 rounded space-y-3"
              onSubmit={async (e) => {
                e.preventDefault();
                const form = new FormData(e.currentTarget);
                try {
                  await apiClient.post(`${SURVEY_API}/templates/`, {
                    survey: Number(form.get("survey")),
                    name: form.get("name"),
                  });
                  setError("");
                  const saved = await apiClient.get<
                    { id: number; name: string; created_at: string }[]
                  >(`${SURVEY_API}/templates/`);
                  setTemplates(saved || []);
                } catch {
                  setError(t("common.error"));
                }
              }}
            >
              <label className="block">
                {t("templates.name")}
                <input name="name" className="border p-2 block" required />
              </label>
              <label className="block">
                {t("templates.survey")}
                <select name="survey" className="border p-2 block" required>
                  {surveys.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.title}
                    </option>
                  ))}
                </select>
              </label>
              <button className="border p-2">{t("templates.save")}</button>
            </form>
          )}
          {!loading && !templates.length && !error && <p>{t("templates.empty")}</p>}
          {templates.map((template) => (
            <article key={template.id} className="bg-white p-6 rounded">
              <h2 className="text-xl">{template.name}</h2>
              {auth.canEdit && (
                <button className="border p-2 mt-3" onClick={() => void useTemplate(template.id)}>
                  {t("templates.use")}
                </button>
              )}
            </article>
          ))}
        </section>
      </div>
    </main>
  );
}
