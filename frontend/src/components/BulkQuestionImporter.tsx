import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient, SURVEY_API } from "../services/api";
import { savePendingFields } from "../services/autosave";
import { Survey } from "../types/survey";
import { parseQuestions } from "../lib/questionImport";
import styles from "./BulkQuestionImporter.module.css";
export default function BulkQuestionImporter({
  surveyId,
  sectionId,
  disabled,
  onApplied,
}: {
  surveyId: number;
  sectionId?: number;
  disabled?: boolean;
  onApplied: (survey: Survey) => void;
}) {
  const { t } = useTranslation("builderExtras");
  const { t: typeLabel } = useTranslation("survey");
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const parsed = useMemo(() => {
    try {
      return { questions: parseQuestions(input, t), error: "" };
    } catch (e) {
      return {
        questions: [],
        error: String(e instanceof Error ? e.message : e),
      };
    }
  }, [input, t]);
  const apply = async () => {
    setBusy(true);
    setError("");
    try {
      await savePendingFields();
      const survey = await apiClient.post<Survey>(
        `${SURVEY_API}/surveys/${surveyId}/bulk-questions/`,
        {
          ...(sectionId ? { section: sectionId } : {}),
          questions: parsed.questions,
        },
      );
      onApplied(survey);
      setInput("");
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <details className={styles.importer}>
      <summary>{t("bulkTitle")}</summary>
      <p>{t("bulkHint")}</p>
      <label>
        {t("pasteLabel")}
        <textarea
          disabled={disabled || busy}
          rows={7}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={t("pasteExample")}
        />
      </label>
      <label>
        {t("jsonFile")}
        <input type="file" accept=".json,application/json" disabled={disabled || busy}
          onChange={async event => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (!file) return;
            setBusy(true);
            setError("");
            setInput("");
            try {
              if (file.size > 2 * 1024 * 1024) throw Error();
              const content = await file.text();
              if (!/^[\[{]/.test(content.trim())) throw Error();
              setInput(content);
            } catch {
              setError(t("jsonFileError"));
            } finally {
              setBusy(false);
            }
          }} />
      </label>
      <details>
        <summary>{t("jsonHelp")}</summary>
        <pre>
          {JSON.stringify(
            [
              {
                question_text: t("sampleNps"),
                question_type: "nps",
                is_required: true,
                validation_rules: { min: 0, max: 10 },
              },
              {
                question: t("sampleChoice"),
                type: "single_choice",
                options: [t("optionOne"), t("optionTwo")],
              },
            ],
            null,
            2,
          )}
        </pre>
      </details>
      {parsed.error && <p role="alert">{parsed.error}</p>}
      {error && <p role="alert">{error}</p>}
      {!!parsed.questions.length && (
        <div className={styles.review}>
          <h3>{t("reviewCount", { count: parsed.questions.length })}</h3>
          <ol>
            {parsed.questions.map((q, i) => (
              <li key={i}>
                <span>{q.question_text}</span>
                <small>{typeLabel(`type_${q.question_type}`)} {q.options.join(" · ")}</small>
              </li>
            ))}
          </ol>
        </div>
      )}
      <button
        type="button"
        disabled={
          disabled || busy || !parsed.questions.length || !!parsed.error
        }
        onClick={apply}
      >
        {busy
          ? t("importing")
          : t("applyCount", { count: parsed.questions.length })}
      </button>
    </details>
  );
}
