import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { ApiError } from "../services/api";
import { savePendingFields } from "../services/autosave";
import type { Survey } from "../types/survey";
import QuestionContent from "./QuestionContent";
import {
  insertBankItem,
  listBank,
  toggleBankFavorite,
  type BankCategory,
  type BankQuestion,
  type QuestionBankItem,
} from "../lib/questionBank";
import styles from "./QuestionBank.module.css";

type Props = {
  surveyId: number;
  sectionId?: number;
  revision?: number;
  disabled?: boolean;
  onApplied: (survey: Survey) => void;
  onConflict?: (error: unknown) => boolean;
};

const CATEGORIES: BankCategory[] = ["feedback", "satisfaction", "events", "research", "custom"];

export default function QuestionBank({
  surveyId,
  sectionId,
  revision,
  disabled,
  onApplied,
  onConflict,
}: Props) {
  const { t } = useTranslation("app");
  const { t: typeT } = useTranslation("survey");
  const [items, setItems] = useState<QuestionBankItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("");
  const [expanded, setExpanded] = useState<number | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await listBank({ search, category: category || undefined });
      setItems(data.results || []);
    } catch {
      setError(t("bank.loadError"));
    } finally {
      setLoading(false);
      setLoaded(true);
    }
  }, [search, category, t]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    setError("");
    setNotice("");
  }, [surveyId, sectionId]);

  const insert = async (item: QuestionBankItem) => {
    setBusy(`insert-${item.id}`);
    setError("");
    setNotice("");
    try {
      await savePendingFields();
      const survey = await insertBankItem(
        surveyId,
        { item: item.id, ...(sectionId ? { section: sectionId } : {}) },
        revision,
      );
      onApplied(survey as Survey);
      setNotice(t("bank.inserted", { title: item.title }));
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && onConflict?.(e)) return;
      if (e instanceof ApiError && e.status === 400) {
        setError(t("bank.insertInvalid"));
      } else {
        setError(String(e));
      }
    } finally {
      setBusy(null);
    }
  };

  const favorite = async (item: QuestionBankItem) => {
    setBusy(`fav-${item.id}`);
    setError("");
    try {
      const result = await toggleBankFavorite(item.id);
      setItems((current) =>
        current.map((row) => (row.id === item.id ? { ...row, favorite: result.favorite } : row)),
      );
    } catch {
      setError(t("bank.favoriteError"));
    } finally {
      setBusy(null);
    }
  };

  return (
    <details className={styles.bank}>
      <summary>{t("bank.title")}</summary>
      <p>{t("bank.hint")}</p>
      <div className={styles.filters}>
        <input
          type="search"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder={t("bank.search")}
          aria-label={t("bank.search")}
        />
        <select
          aria-label={t("bank.categoryLabel")}
          value={category}
          onChange={(event) => setCategory(event.target.value)}
        >
          <option value="">{t("bank.allCategories")}</option>
          {CATEGORIES.map((value) => (
            <option key={value} value={value}>
              {t(`bank.category.${value}`)}
            </option>
          ))}
        </select>
      </div>
      {notice && (
        <p role="status" className={styles.notice}>
          {notice}
        </p>
      )}
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
      {loading && <p role="status">{t("common.loading")}</p>}
      {loaded && !loading && !items.length && !error && (
        <p>{search || category ? t("bank.noMatches") : t("bank.empty")}</p>
      )}
      <ul className={styles.list}>
        {items.map((item) => (
          <li key={item.id} className={styles.item}>
            <div className={styles.itemHead}>
              <strong>{item.title}</strong>
              <span className={styles.badge}>{t(`bank.category.${item.category}`)}</span>
            </div>
            {item.description && <p className={styles.meta}>{item.description}</p>}
            <p className={styles.meta}>
              {item.language.toUpperCase()} ·{" "}
              {t("bank.questionCount", { count: item.questions.length })}
              {item.question_types?.length
                ? ` · ${item.question_types
                    .map((value) => typeT(`type_${value}`, { defaultValue: value }))
                    .join(", ")}`
                : ""}
            </p>
            <div className={styles.actions}>
              <button
                type="button"
                className={styles.secondary}
                aria-expanded={expanded === item.id}
                onClick={() =>
                  setExpanded((current) => (current === item.id ? null : item.id))
                }
              >
                {t("bank.preview")}
              </button>
              <button
                type="button"
                className={styles.secondary}
                disabled={busy === `fav-${item.id}`}
                aria-pressed={item.favorite}
                onClick={() => void favorite(item)}
              >
                {item.favorite ? t("bank.unfavorite") : t("bank.favorite")}
              </button>
              <button
                type="button"
                disabled={disabled || busy === `insert-${item.id}`}
                onClick={() => void insert(item)}
              >
                {busy === `insert-${item.id}` ? t("bank.inserting") : t("bank.insert")}
              </button>
            </div>
            {expanded === item.id && (
              <div className={styles.preview}>
                <ol className={styles.previewList}>
                  {item.questions.map((question: BankQuestion, index: number) => (
                    <li key={index}>
                      <div className={styles.previewText}>
                        <QuestionContent
                          text={question.question_text}
                          html={question.question_html || undefined}
                        />
                      </div>
                      <span className={styles.previewMeta}>
                        {typeT(`type_${question.question_type}`, {
                          defaultValue: question.question_type,
                        })}
                      </span>
                      {!!question.options?.length && (
                        <ul className={styles.previewOptions}>
                          {question.options.map((option) => (
                            <li key={option}>{option}</li>
                          ))}
                        </ul>
                      )}
                    </li>
                  ))}
                </ol>
              </div>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}
