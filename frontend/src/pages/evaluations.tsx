import Head from "next/head";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import LanguageSwitcher from "../components/LanguageSwitcher";
import { useAuth } from "../hooks/useAuth";
import { useLocale } from "../i18n/LocaleProvider";
import { ApiError, apiClient, SURVEY_API } from "../services/api";
import css from "../styles/Evaluations.module.css";

type Space = { id: number; name: string; users: string[] };
type Task = {
  id: number; cycle_name: string; role: string; subject: string;
  questions: { code: string; text: string }[];
};
type Cycle = {
  id: number; name: string; pattern: string; subject: string;
  status: string; submitted: number; total: number;
  can_manage: boolean; can_approve: boolean; can_report: boolean;
};
type Overview = { spaces: Space[]; tasks: Task[]; cycles: Cycle[] };
type Scores = { self_100:number|null; others_100:number|null; gap_100:number|null; self: number | null; others: number | null; gap: number | null };
type Report = Scores & {
  competencies: (Scores & { name: string; groups: Record<string, number | null> })[];
  can_plan: boolean;
  actions: { id: number; title: string; status: string }[];
};
type Mutate = (path: string, data: unknown, notice: string) => Promise<boolean>;
const endpoint = SURVEY_API + "/evaluations/";
const people = ["subject", "manager", "reviewer"] as const;
const groups = ["peers", "reports"] as const;

function useLabels() {
  const { t } = useTranslation("app");
  return (key: string) => t("evaluation." + key);
}

function Creation({spaces, submit}: {spaces: Space[]; submit: Mutate}) {
  const label = useLabels();
  const [rows, setRows] = useState<number[]>([]);
  const nextRow = useRef(0);
  const [pattern, setPattern] = useState("180");
  const [spaceId, setSpace] = useState(spaces[0].id);
  const [choices, setChoices] = useState<Record<string, string>>(() => Object.create(null));
  const space = spaces.find(item => item.id === spaceId) ?? spaces[0];
  const multi = pattern === "360";
  const members = (group: string) => Object.keys(choices).filter(user => choices[user] === group);
  const ready = people.every(role => members(role).length === 1) &&
    (!multi || groups.every(group => members(group).length >= 3));

  function assign(role: string, username: string, single: boolean) {
    const next = Object.fromEntries(Object.entries(choices).filter(([user, current]) =>
      user !== username && !(single && current === role)
    ));
    if (username && choices[username] !== role) next[username] = role;
    setChoices(next);
  }
  return <form className={css.card} onSubmit={event => {
    event.preventDefault();
    const name = String(new FormData(event.currentTarget).get("name")).trim();
    if (!name || !ready || !window.confirm(label("launchConfirm"))) return;
    const form = new FormData(event.currentTarget);
    const behaviors = rows.map(id => ({
      competency: form.get("competency-" + id), self_text: form.get("self-" + id),
      other_text: form.get("other-" + id), reverse: form.has("reverse-" + id),
    }));
    void submit("", {
      ...(behaviors.length ? {behaviors} : {}),
      space: space.id, name, pattern, subject: members("subject")[0],
      manager: members("manager")[0], reviewer: members("reviewer")[0],
      peers: members("peers"), reports: members("reports"),
    }, "created");
  }}>
    <h2>{label("new")}</h2>
    <div className={css.grid}>
      <label>{label("space")}
        <select value={space.id} onChange={event => { setSpace(Number(event.target.value)); setChoices(Object.create(null)); }}>
          {spaces.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </label>
      <label>{label("name")}<input dir="auto" required name="name" maxLength={255} pattern=".*\S.*" /></label>
      <label>{label("pattern")}
        <select value={pattern} onChange={event => {
          setPattern(event.target.value);
          setChoices(Object.fromEntries(Object.entries(choices).filter(([, role]) => role !== "peers" && role !== "reports")));
        }}>
          <option value="180">{label("180")}</option><option value="360">{label("360")}</option>
        </select>
      </label>
    </div>
    <fieldset className={css.group}>
      <legend>{label("behaviors")}</legend>
      <p>{label(rows.length ? "behaviorHint" : "defaultQuestion")}</p>
      {rows.map((id, index) => <div key={id} className={css.behavior}>
        <div className={css.grid}>
          <label>{label("competency")}<input dir="auto" name={"competency-"+id} required maxLength={150} /></label>
          <label>{label("selfPrompt")}<input dir="auto" name={"self-"+id} required maxLength={500} /></label>
          <label>{label("otherPrompt")}<input dir="auto" name={"other-"+id} required maxLength={500} /></label>
        </div>
        <div className={css.row}>
          <label><input type="checkbox" name={"reverse-"+id} /> {label("reverse")}</label>
          <button type="button" onClick={()=>setRows(rows.filter(row=>row!==id))}>{label("removeBehavior")} {index+1}</button>
        </div>
      </div>)}
      <button type="button" disabled={rows.length >= 50} onClick={()=>setRows([...rows, nextRow.current++])}>
        ＋ {label(rows.length ? "addBehavior" : "customize")}
      </button>
    </fieldset>
    <p>{label("independent")}</p>
    {space.users.length < (multi ? 9 : 3) && <p className={css.warning}>{label(multi ? "nine" : "three")}</p>}
    <div className={css.grid}>
      {people.map(role => <label key={role}>{label(role)}
        <select value={members(role)[0] || ""} required onChange={event => assign(role, event.target.value, true)}>
          <option value="">{label("choose")}</option>
          {space.users.map(user => <option key={user} disabled={Object.prototype.hasOwnProperty.call(choices, user) && choices[user] !== role}>{user}</option>)}
        </select>
      </label>)}
    </div>
    {multi && <div className={css.grid}>{groups.map(group =>
      <fieldset key={group} className={css.group}>
        <legend>{label(group)} · {members(group).length}</legend>
        <div>{space.users.map(user => <label key={user}>
          <input type="checkbox" checked={choices[user] === group}
            disabled={Object.prototype.hasOwnProperty.call(choices, user) && choices[user] !== group}
            onChange={() => assign(group, user, false)} />
          <bdi>{user}</bdi>
        </label>)}</div>
      </fieldset>
    )}</div>}
    <p className={css.note}>{label("privacy")}</p>
    <div className={css.row}>
      <span>{label("assignments")} · {2 + members("peers").length + members("reports").length}</span>
      <button className={css.primary} disabled={!ready}>{label("launch")}</button>
    </div>
  </form>;
}

function AnswerForm({task, submit}: {task: Task; submit: Mutate}) {
  const label = useLabels();
  return <details className={css.card}>
    <summary><bdi>{task.cycle_name}</bdi> · <bdi>{task.subject}</bdi> · {label(task.role)}</summary>
    <form onSubmit={event => {
      event.preventDefault();
      if (!window.confirm(label("submitConfirm"))) return;
      const fields = new FormData(event.currentTarget);
      const answers = Object.fromEntries(task.questions.map((q, index) => {
        const value = fields.get("q" + index);
        return [q.code, value === "na" ? null : Number(value)];
      }));
      void submit("tasks/" + task.id + "/", {answers}, "submitted");
    }}>
      <p className={css.note}>{label("privacy")}</p>
      {task.questions.map((question,index) => <fieldset className={css.question} key={question.code}>
        <legend dir="auto">{question.text}</legend>
        <div className={css.scale}>{[1,2,3,4,5,"na"].map(value =>
          <label key={value}>
            <input type="radio" name={"q" + index} value={value} required />
            <span>{label("rate" + value)}</span>
          </label>
        )}</div>
      </fieldset>)}
      <button className={css.primary} disabled={!task.questions.length}>{label("submit")}</button>
    </form>
  </details>;
}

function Results({report, cycle, submit}: {report: Report; cycle: Cycle; submit: Mutate}) {
  const label = useLabels();
  const {locale} = useLocale();
  const numbers = new Intl.NumberFormat(locale,{maximumFractionDigits:2});
  const display = (score: number | null) => score == null ? label("hidden") : numbers.format(score);
  const fields = ["self","others","gap"] as const;
  const [title,setTitle] = useState("");
  return <section className={css.results}>
    <div className={css.row}>
      <h3>{label("report")} · <bdi>{cycle.subject}</bdi></h3>
      <button type="button" onClick={() => window.print()}>{label("print")}</button>
    </div>
    <dl className={css.metrics}>{fields.map(key => <div key={key}>
      <dt>{label(key)}</dt><dd>{display(report[key])}</dd>
    </div>)}</dl>
    <details>
      <summary>{label("normalized")}</summary>
      <dl className={css.metrics}>{fields.map(key => <div key={key}>
        <dt>{label(key)}</dt><dd>{display(report[`${key}_100` as keyof Scores])}</dd>
      </div>)}</dl>
    </details>
    <p>{label("basis")}</p>
    <p>{label(cycle.pattern === "360" ? "weights360" : "weights180")}</p>
    {report.competencies.map((item, index) => <article className={css.competency} key={index}>
      <h3 dir="auto">{item.name}</h3>
      <dl className={css.breakdown}>
        {fields.map(key => <div key={key}><dt>{label(key)}</dt><dd>{display(item[key])}</dd></div>)}
        {Object.entries(item.groups).filter(([role]) => role !== "self").map(([role,score]) =>
          <div key={role}><dt>{label(role)}</dt><dd>{display(score)}</dd></div>)}
      </dl>
    </article>)}
    {report.can_plan && <>
      <h3>{label("plan")}</h3>
      {report.actions.map(action => <div key={action.id} className={css.row}>
        <bdi>{action.title}</bdi>
        {action.status === "closed" ? <span>{label("done")}</span> :
          <button type="button" onClick={() => void submit(cycle.id + "/plan/", {id:action.id,status:"completed"}, "saved")}>{label("complete")}</button>}
      </div>)}
      {report.actions.filter(action => action.status === "open").length < 3 && <form className={css.row} onSubmit={async event => {
        event.preventDefault();
        if (title.trim() && await submit(cycle.id + "/plan/", {title:title.trim()}, "saved")) setTitle("");
      }}>
        <input required value={title} onChange={e => setTitle(e.target.value)} dir="auto" maxLength={200}
          aria-label={label("goal")} placeholder={label("goal")} />
        <button disabled={!title.trim()}>{label("add")}</button>
      </form>}
    </>}
  </section>;
}

export default function Evaluations() {
  const {t} = useTranslation("app");
  const label = useLabels();
  const auth = useAuth();
  const {locale,direction} = useLocale();
  const [data,setData] = useState<Overview>();
  const [shown,setShown] = useState<{id:number; report:Report}>();
  const [creating,setCreating] = useState(false);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [notice,setNotice] = useState("");
  const lock = useRef(false);
  const feedback = useRef<HTMLDivElement>(null);

  async function run(work: () => Promise<void>) {
    if (lock.current) return false;
    lock.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await work();
      return true;
    } catch (e) {
      setShown(undefined);
      const denied = e instanceof ApiError && [401,403,404].includes(e.status);
      if (denied) setData(undefined);
      setError(denied ? "denied" : e instanceof ApiError && e.status === 400 ? "invalid" : "failed");
      feedback.current?.scrollIntoView({block:"center"});
      return false;
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  async function load() {
    const next = await apiClient.get<Overview>(endpoint + "?lang=" + locale);
    setData(next);
  }
  useEffect(() => {
    if (!auth.authenticated || !auth.tenant) return;
    let active = true;
    setData(undefined);
    setShown(undefined);
    apiClient.get<Overview>(endpoint + "?lang=" + locale)
      .then(result => {if (active) {setData(result); setError("");}})
      .catch(() => {if (active) setError("failed");});
    return () => {active = false;};
  }, [auth.authenticated, auth.tenant, locale]);

  async function fetchReport(id: number) {
    const report = await apiClient.get<Report>(endpoint + id + "/report/?lang=" + locale);
    setShown({id,report});
  }
  const submit: Mutate = (path, body, noticeKey) => run(async () => {
    await apiClient.post(endpoint + path, body);
    setNotice(noticeKey);
    if (path.endsWith("/plan/") && shown) {
      await fetchReport(shown.id);
    } else {
      if (!path) setCreating(false);
      setShown(undefined);
      setData(undefined);
      await load();
    }
  });
  function act(cycle:Cycle, action:string) {
    const needsReason = ["revoke","reopen"].includes(action);
    const reason = needsReason ? window.prompt(label(action + "Confirm"))?.trim() : undefined;
    if (needsReason ? !reason : !window.confirm(label(action + "Confirm"))) return;
    void submit(cycle.id + "/" + action + "/", {reason}, "saved");
  }

  return <main className={css.page} dir={direction} lang={locale}>
    <Head><title>{label("title")} · {t("brand")}</title></Head>
    <div className={css.container}>
      <nav className={css.row}><Link href="/workspace">{t("nav.workspace")}</Link><LanguageSwitcher /></nav>
      <header className={css.hero}>
        <div><h1>{label("title")}</h1><p>{label("intro")}</p></div>
        {!!data?.spaces.length && <button type="button" disabled={busy} onClick={() => setCreating(!creating)}
          aria-expanded={creating}>{creating ? t("surveys.cancel") : "＋ " + label("new")}</button>}
      </header>
      <div ref={feedback} aria-live="polite">
        {error && <p className={css.warning} role="alert">{label(error)}</p>}
        {notice && <p className={css.note} role="status">{label(notice)}</p>}
        {(!data && !error || busy) && <p role="status">{t("common.loading")}</p>}
      </div>
      <fieldset className={css.body} disabled={busy}>
        {creating && data?.spaces.length ? <Creation spaces={data.spaces} submit={submit}/> : null}
        <div className={css.row}>
          <h2>{label("tasks")} {data && <small>{data.tasks.length}</small>}</h2>
          <button type="button" onClick={() => void run(async () => {setShown(undefined);await load();})}>{label("refresh")}</button>
        </div>
        {data && !data.tasks.length && <p>{label("noTasks")}</p>}
        {data?.tasks.map(task => <AnswerForm key={task.id} task={task} submit={submit}/>)}
        <h2>{label("cycles")}</h2>
        {data && !data.cycles.length && <p>{label("empty")}</p>}
        {data?.cycles.map(cycle => {
          const actions:string[] = [];
          if (cycle.can_approve) actions.push("approve");
          if (cycle.can_manage) {
            if (cycle.status === "open") actions.push("compute");
            if (cycle.status === "approved") actions.push("release");
            if (cycle.status === "released") actions.push("revoke");
            if (["computed","approved","released","revoked"].includes(cycle.status)) actions.push("reopen");
          }
          const expanded = shown?.id === cycle.id && cycle.can_report;
          return <article key={cycle.id} className={expanded ? css.selected : css.card}>
            <div className={css.row}>
              <h3><bdi>{cycle.name}</bdi> · <bdi>{cycle.subject}</bdi></h3>
              <span className={css.badge}><bdi>{cycle.pattern}°</bdi> · {label(cycle.status)}</span>
            </div>
            {cycle.can_manage && <div className={css.row}>
              <span>{label("participation")} <bdi>{cycle.submitted} / {cycle.total}</bdi></span>
              <progress max={cycle.total || 1} value={cycle.submitted} aria-label={label("participation")}/>
            </div>}
            <div className={css.controls}>
              {cycle.can_report && <button type="button" aria-expanded={!!expanded}
                onClick={() => expanded ? setShown(undefined) : void run(() => fetchReport(cycle.id))}>
                {label(expanded ? "hide" : "report")}
              </button>}
              {actions.map(action => <button key={action} type="button"
                className={["revoke","reopen"].includes(action) ? css.danger : css.primary}
                disabled={(action === "compute" && (!cycle.total || cycle.submitted < cycle.total)) ||
                  (action === "approve" && cycle.can_report && !expanded)}
                onClick={() => act(cycle,action)}>{label(action)}</button>)}
            </div>
            {expanded && shown && <Results report={shown.report} cycle={cycle} submit={submit}/>}
          </article>;
        })}
      </fieldset>
    </div>
  </main>;
}
