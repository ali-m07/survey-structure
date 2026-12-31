import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/router";
import { useTranslation } from "react-i18next";
import { useLocale } from "../i18n/LocaleProvider";
import { ApiError, API_BASE_URL, SURVEY_API, apiClient } from "../services/api";
import { savePendingFields } from "../services/autosave";
import {
  diagnoseProposal,
  normalizeProposal,
  type Proposal,
  type ProposalQuestion,
} from "../lib/proposalDiagnostics";
import { QUESTION_GROUPS, type Survey } from "../types/survey";
import ProposalReview, { type AlternativesResult } from "./ProposalReview";
import styles from "./GoalSurveyComposer.module.css";

type LanguageCode = "fa" | "en" | "fr";
type AIPolicy = { enabled: boolean; daily_calls: number; calls_used: number };
const policyURL = `${SURVEY_API}/ai-policy/`;
const LANGUAGES: LanguageCode[] = ["fa", "en", "fr"];

type GenerateResponse = {
  status: "ok" | "unavailable" | "timeout" | "invalid";
  proposal?: unknown;
  brief?: Record<string, unknown>;
  error?: string;
  diagnostics?: unknown;
};

type Props = {
  surveyId: number;
  language: string;
  revision?: number;
  disabled?: boolean;
  onApplied: (survey: Survey) => void;
  onConflict?: (error: unknown) => boolean;
};

function briefLanguage(language: string): LanguageCode {
  return (LANGUAGES as string[]).includes(language) ? (language as LanguageCode) : "fa";
}

function splitTopics(value: string): string[] {
  const seen = new Set<string>();
  const topics: string[] = [];
  for (const part of value.split(/[,\n]/)) {
    const topic = part.trim();
    if (topic && !seen.has(topic) && topics.length < 10) {
      seen.add(topic);
      topics.push(topic);
    }
  }
  return topics;
}

function errorDetail(data: unknown): string {
  if (typeof data === "string") return data;
  if (data && typeof data === "object") {
    const record = data as Record<string, unknown>;
    if (typeof record.detail === "string") return record.detail;
    if (typeof record.error === "string") return record.error;
    if (typeof record.detail === "object") return JSON.stringify(record.detail);
  }
  return "";
}

export default function GoalSurveyComposer({
  surveyId,
  language,
  revision,
  disabled = false,
  onApplied,
  onConflict,
}: Props) {
  const { t } = useTranslation("generator");
  const router = useRouter();
  const { direction } = useLocale();
  const [policy, setPolicy] = useState<AIPolicy | null>(null);
  const [policyBusy, setPolicyBusy] = useState(false);
  const [policyError, setPolicyError] = useState(false);
  useEffect(() => {
    let live = true;
    apiClient.get<AIPolicy>(policyURL).then((value) => {
      if (live) setPolicy(value);
    }).catch(() => {});
    return () => { live = false; };
  }, [surveyId]);

  async function savePolicy(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!policy) return;
    setPolicyBusy(true);
    setPolicyError(false);
    try {
      setPolicy(await apiClient.patch<AIPolicy>(policyURL, {
        enabled: policy.enabled, daily_calls: policy.daily_calls,
      }));
    } catch {
      setPolicyError(true);
    } finally {
      setPolicyBusy(false);
    }
  }
  const [objective, setObjective] = useState("");
  const [audience, setAudience] = useState("");
  const [languageCode, setLanguageCode] = useState<LanguageCode>(briefLanguage(language));
  const [count, setCount] = useState(6);
  const [types, setTypes] = useState<string[]>([]);
  const [tone, setTone] = useState("");
  const [topics, setTopics] = useState("");
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [busy, setBusy] = useState<"generate" | "apply" | null>(null);
  const [error, setError] = useState("");
  const [failureStatus, setFailureStatus] = useState("");
  const [success, setSuccess] = useState(false);
  const generateButton = useRef<HTMLButtonElement>(null);
  const active = useRef<AbortController | null>(null);
  const requestId = useRef(0);

  useEffect(() => {
    requestId.current += 1;
    active.current?.abort();
    setProposal(null);
    setBusy(null);
    setError("");
    setFailureStatus("");
    setSuccess(false);
    setLanguageCode(briefLanguage(language));
    return () => {
      requestId.current += 1;
      active.current?.abort();
    };
  }, [surveyId, language]);

  useEffect(() => {
    if (success && !busy) generateButton.current?.focus();
  }, [success, busy]);

  const brief = useMemo(
    () => ({
      audience: audience.trim(),
      objective: objective.trim(),
      language: languageCode,
      count,
      types,
      tone: tone.trim(),
      topics: splitTopics(topics),
    }),
    [audience, objective, languageCode, count, types, tone, topics],
  );

  const diagnostics = useMemo(
    () => (proposal ? diagnoseProposal(proposal).warnings : []),
    [proposal],
  );

  async function post<T>(
    action: string,
    body: unknown,
    signal: AbortSignal,
    headers?: Record<string, string>,
  ): Promise<T> {
    const token = localStorage.getItem("token");
    const tenant = localStorage.getItem("tenant");
    const response = await fetch(
      `${API_BASE_URL}${SURVEY_API}/surveys/${surveyId}/${action}/`,
      {
        method: "POST",
        signal,
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Token ${token}` } : {}),
          ...(tenant ? { "X-Tenant-ID": tenant } : {}),
          ...(headers || {}),
        },
        body: JSON.stringify(body),
      },
    );
    let data: unknown = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok) {
      const detail = errorDetail(data);
      let message = detail || t("failed");
      if (response.status === 503) {
        const status = (data as { status?: string } | null)?.status || "unavailable";
        if (status === "timeout") message = t("timeout");
        else if (status === "unavailable") message = t("unavailable");
        else if (status === "invalid") message = t("invalidOutput");
      } else if (response.status === 401 || response.status === 403) {
        message = t("permission");
      }
      throw new ApiError(message, response.status, data);
    }
    return data as T;
  }

  function statusMessage(status: string): string {
    if (status === "timeout") return t("timeout");
    if (status === "invalid") return t("invalidOutput");
    if (status === "unavailable") return t("unavailable");
    return t("failed");
  }

  async function generate() {
    if (disabled || busy || !objective.trim()) return;
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    const id = ++requestId.current;
    setBusy("generate");
    setError("");
    setFailureStatus("");
    setSuccess(false);
    try {
      const result = await post<GenerateResponse>(
        "generate",
        { brief },
        controller.signal,
      );
      if (id !== requestId.current) return;
      if (result.status !== "ok") {
        // Preserve the brief and any manual edits; never fabricate a proposal.
        setFailureStatus(result.status);
        setError(statusMessage(result.status));
        return;
      }
      const next = normalizeProposal(result.proposal);
      if (!next) {
        setFailureStatus("invalid");
        setError(t("invalidOutput"));
        return;
      }
      setProposal(next);
    } catch (reason) {
      if (controller.signal.aborted || id !== requestId.current) return;
      if (reason instanceof ApiError && reason.status === 503) {
        const status =
          ((reason.data as { status?: string } | null)?.status as string) ||
          "unavailable";
        setFailureStatus(status);
        setError(statusMessage(status));
      } else {
        setError(reason instanceof Error ? reason.message : t("failed"));
      }
    } finally {
      if (id === requestId.current) setBusy(null);
    }
  }

  async function apply() {
    if (!proposal || disabled || busy) return;
    const controller = new AbortController();
    active.current = controller;
    const id = ++requestId.current;
    setBusy("apply");
    setError("");
    setFailureStatus("");
    try {
      await savePendingFields();
      if (controller.signal.aborted || id !== requestId.current) return;
      const headers =
        typeof revision === "number" ? { "If-Match": `"${revision}"` } : undefined;
      const result = await post<Survey | { survey: Survey }>(
        "apply-generated",
        { proposal },
        controller.signal,
        headers,
      );
      if (id !== requestId.current) return;
      onApplied("survey" in result ? result.survey : result);
      setProposal(null);
      setSuccess(true);
    } catch (reason) {
      if (controller.signal.aborted || id !== requestId.current) return;
      if (reason instanceof ApiError && reason.status === 409 && onConflict?.(reason)) {
        return;
      }
      setError(reason instanceof Error ? reason.message : t("failed"));
    } finally {
      if (id === requestId.current) setBusy(null);
    }
  }

  async function requestAlternatives(item: ProposalQuestion): Promise<AlternativesResult> {
    const controller = new AbortController();
    active.current = controller;
    try {
      const result = await post<AlternativesResult>(
        "generate/alternatives",
        { item, brief },
        controller.signal,
      );
      return {
        status: result.status || "ok",
        alternatives: Array.isArray(result.alternatives) ? result.alternatives : [],
        error: result.error,
      };
    } catch (reason) {
      if (reason instanceof ApiError) {
        const data = reason.data as { status?: string; error?: string } | null;
        const status = data?.status || (reason.status === 503 ? "unavailable" : "invalid");
        return { status, alternatives: [], error: data?.error || reason.message };
      }
      return { status: "unavailable", alternatives: [], error: t("alternativesFailed") };
    }
  }

  function toggleType(type: string) {
    setTypes((previous) =>
      previous.includes(type)
        ? previous.filter((entry) => entry !== type)
        : [...previous, type],
    );
  }

  return (
    <details className={styles.composer} dir={direction} open={router.query.ai === "1"}>
      <summary className={styles.heading}>
        <span>
          <strong>{t("title")}</strong>
          <span className={styles.intro}>{t("intro")}</span>
        </span>
      </summary>
      <div className={styles.body}>
        {policy && (
          <form onSubmit={savePolicy}>
            <fieldset disabled={policyBusy}>
              <legend>{t("policyTitle")}</legend>
              <label>
                <input type="checkbox" checked={policy.enabled}
                  onChange={(event) => setPolicy({ ...policy, enabled: event.target.checked })} />
                {t("policyEnable")}
              </label>
              <label className={styles.field}>
                {t("policyLimit")}
                <input type="number" required min={1} max={200} value={policy.daily_calls || ""}
                  onChange={(event) => setPolicy({ ...policy, daily_calls: Number(event.target.value) })} />
              </label>
              <button type="submit">{t("policySave")}</button>
              {policyError && <p role="alert">{t("failed")}</p>}
            </fieldset>
          </form>
        )}
        <label className={styles.field}>
          {t("goal")}
          <textarea
            dir="auto"
            value={objective}
            onChange={(event) => setObjective(event.target.value)}
            placeholder={t("placeholder")}
            maxLength={500}
            rows={3}
            disabled={disabled || !!busy}
          />
        </label>
        <div className={styles.fields}>
          <label className={styles.field}>
            {t("audience")}
            <input
              dir="auto"
              value={audience}
              onChange={(event) => setAudience(event.target.value)}
              placeholder={t("audiencePlaceholder")}
              maxLength={200}
              disabled={disabled || !!busy}
            />
          </label>
          <label className={styles.field}>
            {t("languageLabel")}
            <select
              value={languageCode}
              onChange={(event) => setLanguageCode(event.target.value as LanguageCode)}
              disabled={disabled || !!busy}
            >
              {LANGUAGES.map((code) => (
                <option key={code} value={code}>
                  {t(`languageNames.${code}`)}
                </option>
              ))}
            </select>
          </label>
          <label className={styles.field}>
            {t("count")}
            <input
              type="number"
              min={1}
              max={50}
              value={count}
              onChange={(event) =>
                setCount(Math.max(1, Math.min(50, Number(event.target.value) || 1)))
              }
              disabled={disabled || !!busy}
            />
          </label>
        </div>
        <fieldset className={styles.typeField} disabled={disabled || !!busy}>
          <legend>{t("desiredTypes")}</legend>
          <p className={styles.typeHint}>{t("desiredTypesHint")}</p>
          {QUESTION_GROUPS.map((group) => (
            <div key={group.group} className={styles.typeGroup}>
              <span>{t(`groups.${group.group}`, { defaultValue: group.group })}</span>
              <div className={styles.typeOptions}>
                {group.types.map((type) => (
                  <label key={type} className={styles.typeOption}>
                    <input
                      type="checkbox"
                      checked={types.includes(type)}
                      onChange={() => toggleType(type)}
                    />
                    {t(`types.${type}`, { defaultValue: type })}
                  </label>
                ))}
              </div>
            </div>
          ))}
        </fieldset>
        <div className={styles.fields}>
          <label className={styles.field}>
            {t("tone")}
            <input
              dir="auto"
              value={tone}
              onChange={(event) => setTone(event.target.value)}
              placeholder={t("tonePlaceholder")}
              maxLength={50}
              disabled={disabled || !!busy}
            />
          </label>
          <label className={styles.field}>
            {t("topics")}
            <input
              dir="auto"
              value={topics}
              onChange={(event) => setTopics(event.target.value)}
              placeholder={t("topicsPlaceholder")}
              disabled={disabled || !!busy}
            />
          </label>
        </div>
        <div className={styles.actions}>
          <button
            type="button"
            className={styles.primary}
            disabled={disabled || !!busy || !objective.trim()}
            ref={generateButton}
            onClick={generate}
          >
            {busy === "generate" ? t("generating") : t("generate")}
          </button>
          {failureStatus && (
            <button
              type="button"
              className={styles.secondary}
              disabled={disabled || !!busy}
              onClick={generate}
            >
              {t("retry")}
            </button>
          )}
          <span>{t("manual")}</span>
        </div>
        {busy === "generate" && (
          <p className={styles.notice} role="status">
            {t("waiting")}
          </p>
        )}
        {error && (
          <p className={styles.error} role="alert">
            {error}
          </p>
        )}
        {success && (
          <p className={styles.notice} role="status">
            {t("success")}
          </p>
        )}
        {proposal && (
          <ProposalReview
            proposal={proposal}
            diagnostics={diagnostics}
            disabled={disabled}
            busy={busy === "apply" ? "apply" : null}
            onProposalChange={setProposal}
            onApply={apply}
            onDiscard={() => {
              setProposal(null);
              setError("");
              setFailureStatus("");
              generateButton.current?.focus();
            }}
            onRequestAlternatives={requestAlternatives}
            onError={setError}
          />
        )}
      </div>
    </details>
  );
}
