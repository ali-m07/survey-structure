import { useState } from "react";
import { useTranslation } from "react-i18next";
import { apiClient, SURVEY_API } from "../services/api";
import css from "../styles/Evaluations.module.css";

type Cycle = {id: number; name: string; status: string; starts_at: string | null; ends_at: string | null};
const endpoint = SURVEY_API + "/evaluation/cycles/";
const lifecycle: Record<string, string[]> = {
  draft: ["nominate", "launch", "cancel"],
  nomination: ["accept_nominations", "cancel"],
  approval: ["launch", "cancel"],
  scheduled: ["launch", "cancel"],
  open: ["pause", "close", "cancel"],
  paused: ["resume", "close", "cancel"],
  closed: ["score", "reopen"],
  review: ["reopen"],
  approved: ["reopen"],
  released: ["follow_up", "archive", "reopen"],
  follow_up: ["archive", "reopen"],
  archived: ["reopen"],
};
const direct = new Set(["launch", "close", "score", "reopen"]);

export default function TokenCycles() {
  const { t } = useTranslation("app");
  const label = (key: string) => t("evaluation." + key);
  const [cycles, setCycles] = useState<Cycle[]>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);

  async function run(work: () => Promise<void>) {
    setBusy(true);
    setError(false);
    try {
      await work();
      const data = await apiClient.get<{results: Cycle[]}>(endpoint);
      setCycles(data.results);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  function apply(cycle: Cycle, action: string, schedule?: string) {
    const auditRequired = !direct.has(action) || action === "reopen";
    const reason = auditRequired ? window.prompt(label("cycleReason"))?.trim() : undefined;
    if (auditRequired && !reason) return;
    if (!auditRequired && !schedule && !window.confirm(label("cycleConfirm"))) return;
    const route = direct.has(action) ? action : "lifecycle/" + action;
    void run(async () => {
      const body = schedule ? { starts_at: new Date(schedule).toISOString() } : {reason};
      await apiClient.post(endpoint + cycle.id + "/" + route + "/", body);
    });
  }

  return <section className={css.card}>
    <h2>{label("tokenCycles")}</h2>
    <button type="button" disabled={busy} onClick={() => void run(async () => {})}>{label("refresh")}</button>
    {error && <p role="alert">{label("failed")}</p>}
    {cycles?.length === 0 && <p>{label("empty")}</p>}
    {cycles?.map(cycle => <article className={css.card} key={cycle.id}>
      <h3><bdi>{cycle.name}</bdi></h3>
      <p>{label(cycle.status)} {cycle.starts_at && <time dateTime={cycle.starts_at}>· {new Date(cycle.starts_at).toLocaleString()}</time>}</p>
      <fieldset className={css.controls} disabled={busy}>
        {lifecycle[cycle.status]?.map(action => <button type="button" key={action}
          onClick={() => apply(cycle, action)}>{label(action === "cancel" ? "cancelCycle" : action)}</button>)}
      </fieldset>
      {lifecycle[cycle.status]?.includes("launch") && <form onSubmit={event => {
        event.preventDefault();
        const date = new FormData(event.currentTarget).get("starts_at");
        if (typeof date === "string" && date) apply(cycle, "launch", date);
      }}>
        <label>{label("scheduleAt")} <input name="starts_at" type="datetime-local" required disabled={busy} /></label>
        <button disabled={busy}>{label("schedule")}</button>
      </form>}
    </article>)}
  </section>;
}
