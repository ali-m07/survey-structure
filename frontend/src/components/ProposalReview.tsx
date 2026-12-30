import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  reorderItem,
  removeItem,
  type Diagnostic,
  type Proposal,
  type ProposalQuestion,
} from "../lib/proposalDiagnostics";
import {
  QUESTION_CAPABILITIES,
  QUESTION_GROUPS,
  QUESTION_TYPES,
} from "../types/survey";
import styles from "./ProposalReview.module.css";

export type AlternativesResult = {
  status: string;
  alternatives: string[];
  error?: string;
};

type Props = {
  proposal: Proposal;
  diagnostics: Diagnostic[];
  disabled?: boolean;
  busy: "apply" | null;
  onProposalChange: (next: Proposal) => void;
  onApply: () => void;
  onDiscard: () => void;
  onRequestAlternatives: (item: ProposalQuestion) => Promise<AlternativesResult>;
  onError: (message: string) => void;
};

const OPTION_TYPES = new Set(
  QUESTION_TYPES.filter((type) => QUESTION_CAPABILITIES[type]?.options),
);

function parseOptions(value: string): string[] {
  const seen = new Set<string>();
  const options: string[] = [];
  for (const part of value.split(/[,\n]/)) {
    const option = part.trim();
    if (option && !seen.has(option)) {
      seen.add(option);
      options.push(option);
    }
  }
  return options;
}

function ReviewQuestion({
  question,
  index,
  diagnostics,
  disabled,
  busy,
  onUpdate,
  onMove,
  onRemove,
  onRequestAlternatives,
}: {
  question: ProposalQuestion;
  index: number;
  diagnostics: Diagnostic[];
  disabled: boolean;
  busy: "apply" | null;
  onUpdate: (next: ProposalQuestion) => void;
  onMove: (offset: -1 | 1) => void;
  onRemove: () => void;
  onRequestAlternatives: (item: ProposalQuestion) => Promise<AlternativesResult>;
}) {
  const { t } = useTranslation("generator");
  const [optionsText, setOptionsText] = useState(question.options.join("\n"));
  const [alternatives, setAlternatives] = useState<string[]>([]);
  const [alternativeError, setAlternativeError] = useState("");
  const [regenerating, setRegenerating] = useState(false);
  const locked = disabled || !!busy || regenerating;
  const supportsOptions = OPTION_TYPES.has(question.question_type);

  async function regenerate() {
    if (locked) return;
    setRegenerating(true);
    setAlternativeError("");
    setAlternatives([]);
    try {
      const result = await onRequestAlternatives(question);
      if (result.status === "ok" && result.alternatives.length) {
        setAlternatives(result.alternatives);
      } else if (result.status === "unavailable") {
        setAlternativeError(t("alternativesUnavailable"));
      } else if (result.status === "timeout") {
        setAlternativeError(t("timeout"));
      } else {
        setAlternativeError(t("alternativesFailed"));
      }
    } catch {
      setAlternativeError(t("alternativesFailed"));
    } finally {
      setRegenerating(false);
    }
  }

  return (
    <div className={styles.question}>
      <div className={styles.questionHead}>
        <span className={styles.index}>{index + 1}</span>
        <div className={styles.badges}>
          {diagnostics.map((warning) => (
            <span
              key={`${warning.code}-${warning.question_index}`}
              className={styles.badge}
              title={t(warning.message_key, { defaultValue: warning.code })}
            >
              {t(warning.message_key, { defaultValue: warning.code })}
            </span>
          ))}
        </div>
        <div className={styles.itemActions}>
          <button
            type="button"
            className={styles.iconButton}
            onClick={() => onMove(-1)}
            disabled={locked || index === 0}
            aria-label={t("moveUp")}
            title={t("moveUp")}
          >
            ↑
          </button>
          <button
            type="button"
            className={styles.iconButton}
            onClick={() => onMove(1)}
            disabled={locked}
            aria-label={t("moveDown")}
            title={t("moveDown")}
          >
            ↓
          </button>
          <button
            type="button"
            className={styles.iconButton}
            onClick={onRemove}
            disabled={locked}
            aria-label={t("remove")}
            title={t("remove")}
          >
            ×
          </button>
        </div>
      </div>
      <label className={styles.field}>
        {t("questionText")}
        <textarea
          dir="auto"
          value={question.question_text}
          disabled={locked}
          maxLength={2000}
          rows={2}
          onChange={(event) => onUpdate({ ...question, question_text: event.target.value })}
        />
      </label>
      <div className={styles.row}>
        <label className={styles.field}>
          {t("questionType")}
          <select
            value={question.question_type}
            disabled={locked}
            onChange={(event) => {
              const nextType = event.target.value;
              const keepsOptions = OPTION_TYPES.has(nextType);
              onUpdate({
                ...question,
                question_type: nextType,
                options: keepsOptions ? question.options : [],
              });
              if (!keepsOptions) setOptionsText("");
            }}
          >
            {QUESTION_GROUPS.map((group) => (
              <optgroup
                key={group.group}
                label={t(`groups.${group.group}`, { defaultValue: group.group })}
              >
                {group.types.map((type) => (
                  <option key={type} value={type}>
                    {t(`types.${type}`, { defaultValue: type })}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
        <label className={styles.checkbox}>
          <input
            type="checkbox"
            checked={question.is_required}
            disabled={locked}
            onChange={(event) =>
              onUpdate({ ...question, is_required: event.target.checked })
            }
          />
          {t("required")}
        </label>
      </div>
      {supportsOptions && (
        <label className={styles.field}>
          {t("options")}
          <textarea
            dir="auto"
            value={optionsText}
            disabled={locked}
            rows={3}
            placeholder={t("optionsPlaceholder")}
            onChange={(event) => {
              setOptionsText(event.target.value);
              onUpdate({ ...question, options: parseOptions(event.target.value) });
            }}
          />
        </label>
      )}
      <div className={styles.alternatives}>
        <button
          type="button"
          className={styles.secondary}
          onClick={regenerate}
          disabled={locked || !question.question_text.trim()}
        >
          {regenerating ? t("regenerating") : t("regenerate")}
        </button>
        {alternativeError && (
          <p className={styles.error} role="alert">
            {alternativeError}
          </p>
        )}
        {alternatives.length > 0 && (
          <ul className={styles.alternativeList}>
            {alternatives.map((alternative, altIndex) => (
              <li key={altIndex}>
                <span dir="auto">{alternative}</span>
                <button
                  type="button"
                  className={styles.secondary}
                  disabled={locked}
                  onClick={() => {
                    onUpdate({ ...question, question_text: alternative });
                    setAlternatives([]);
                  }}
                >
                  {t("useAlternative")}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

export default function ProposalReview({
  proposal,
  diagnostics,
  disabled = false,
  busy,
  onProposalChange,
  onApply,
  onDiscard,
  onRequestAlternatives,
  onError,
}: Props) {
  const { t } = useTranslation("generator");
  const headingId = useId();
  const total = proposal.sections.reduce(
    (count, section) => count + section.questions.length,
    0,
  );
  const warningsByIndex = new Map<number, Diagnostic[]>();
  let flatIndex = 0;
  proposal.sections.forEach((section) => {
    section.questions.forEach(() => {
      warningsByIndex.set(flatIndex, []);
      flatIndex += 1;
    });
  });
  diagnostics.forEach((warning) => {
    const list = warningsByIndex.get(warning.question_index);
    if (list) list.push(warning);
  });

  function updateQuestion(sectionIndex: number, questionIndex: number, next: ProposalQuestion) {
    const sections = proposal.sections.map((section, si) =>
      si === sectionIndex
        ? {
            ...section,
            questions: section.questions.map((question, qi) =>
              qi === questionIndex ? next : question,
            ),
          }
        : section,
    );
    onProposalChange({ ...proposal, sections });
  }

  const headingWarnings = diagnostics.length;
  let runningIndex = 0;

  return (
    <section className={styles.review} aria-labelledby={headingId}>
      <div className={styles.reviewHead}>
        <h3 id={headingId}>{t("review")}</h3>
        <span role="status">{t("selected", { count: total })}</span>
      </div>
      <p className={styles.notice}>{t("unsaved")}</p>
      <h4>{proposal.title || t("review")}</h4>
      {proposal.description && <p dir="auto">{proposal.description}</p>}
      <div className={styles.diagnosticSummary}>
        <strong>{t("diagnosticsTitle")}</strong>
        <span>
          {headingWarnings
            ? t("diagnosticsSummary", { count: headingWarnings })
            : t("diagnosticsClean")}
        </span>
        <small>{t("diagnosticsNote")}</small>
      </div>
      {proposal.sections.map((section, sectionIndex) => (
        <div key={sectionIndex} className={styles.section}>
          <h4>{section.title}</h4>
          {section.questions.map((question, questionIndex) => {
            const currentIndex = runningIndex;
            runningIndex += 1;
            return (
              <ReviewQuestion
                key={`${sectionIndex}-${questionIndex}`}
                question={question}
                index={currentIndex}
                diagnostics={warningsByIndex.get(currentIndex) || []}
                disabled={disabled}
                busy={busy}
                onUpdate={(next) => updateQuestion(sectionIndex, questionIndex, next)}
                onMove={(offset) => {
                  const next = reorderItem(proposal, sectionIndex, questionIndex, offset);
                  if (next !== proposal) onProposalChange(next);
                }}
                onRemove={() => {
                  const next = removeItem(proposal, sectionIndex, questionIndex);
                  if (next.sections.length) onProposalChange(next);
                  else onError(t("removeLastQuestion"));
                }}
                onRequestAlternatives={onRequestAlternatives}
              />
            );
          })}
        </div>
      ))}
      <div className={styles.actions}>
        <button
          type="button"
          className={styles.primary}
          disabled={disabled || !!busy || !total}
          onClick={onApply}
        >
          {busy === "apply" ? t("applying") : t("apply", { count: total })}
        </button>
        <button
          type="button"
          className={styles.secondary}
          disabled={!!busy}
          onClick={onDiscard}
        >
          {t("discard")}
        </button>
      </div>
    </section>
  );
}
