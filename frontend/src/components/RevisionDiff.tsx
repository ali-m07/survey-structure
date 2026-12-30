import { useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient, SURVEY_API } from "../services/api";

const impact = {
  text: "impactText", options: "impactOptions", order: "impactOrder",
  logic: "impactLogic", added: "impactItem", removed: "impactItem",
};
type Change = {
  kind: "survey" | "section" | "question";
  id: number | null;
  field: keyof typeof impact;
  before: unknown;
  after: unknown;
};

function display(value: unknown) {
  if (value === null) return "—";
  if (typeof value === "string") return value;
  const entries = Object.entries(value as Record<string, unknown>);
  return entries.map(([key, data]) =>
    key + " · " + (typeof data === "string" ? data : JSON.stringify(data))
  ).join("\n");
}

export default function RevisionDiff({surveyId, number}: {surveyId: number; number: number}) {
  const { t } = useTranslation("survey");
  const [changes, setChanges] = useState<Change[]>();
  const [state, setState] = useState<"idle" | "loading" | "error">("idle");
  async function load() {
    setState("loading");
    setChanges(undefined);
    try {
      setChanges(await apiClient.get<Change[]>(
        `${SURVEY_API}/surveys/${surveyId}/revisions/${number}/diff/`
      ));
      setState("idle");
    } catch {
      setState("error");
    }
  }
  return (
    <details style={{width: "100%", minWidth: 0, overflowWrap: "anywhere"}}
      onToggle={event => { if (event.currentTarget.open) void load(); }}>
      <summary style={{cursor: "pointer"}}>{t("history.compare")}</summary>
      <div aria-live="polite">
        {state === "loading" && t("history.loading")}
        {state === "error" && t("history.loadFailed")}
        {changes?.length === 0 && t("history.unchanged")}
      </div>
      {changes?.map(({kind, id, field, before, after}) => (
        <article key={kind + id + field} style={{paddingBlock: 12, borderTop: "1px solid #e7dfe7"}}>
          <strong>{t("history." + kind)} {id} · {t("history." + field)}</strong>
          <dl style={{whiteSpace: "pre-wrap"}}>
            <dt>{t("history.before")}</dt><dd dir="auto">{display(before)}</dd>
            <dt>{t("history.after")}</dt><dd dir="auto">{display(after)}</dd>
          </dl>
          <p>{t("history." + impact[field])}</p>
        </article>
      ))}
    </details>
  );
}
