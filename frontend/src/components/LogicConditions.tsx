import { useTranslation } from "react-i18next";
import type { Condition, Predicate, Question, Rules } from "../types/survey";
import styles from "./LogicConditions.module.css";

type Route = NonNullable<Rules["routes"]>[number];

function initial(q: Question): Predicate {
  const kind = q.question_type;
  const value = kind === "boolean" ? true :
    kind === "nps" ? 0 : kind === "rating" ? q.validation_rules.min ?? 1 :
    kind === "number" ? q.validation_rules.min ?? 0 : q.options?.[0];
  if (["matrix", "ranking"].includes(kind) || value === undefined)
    return { question: q.id, operator: "answered" };
  return { question: q.id, operator: kind === "multiple_choice" ? "contains" : "equals", value };
}

function countNodes(node: Condition): number {
  if ("question" in node) return 1;
  return 1 + ("all" in node ? node.all : node.any).reduce((sum, child) => sum + countNodes(child), 0);
}

function Leaf({ sources, predicate, change, optional, sourceLabel }: {
  sources: Question[];
  predicate?: Predicate;
  change: (next?: Condition) => void;
  optional: boolean;
  sourceLabel: string;
}) {
  const { t } = useTranslation("survey");
  const { t: extra } = useTranslation("builderExtras");
  const source = sources.find(q => q.id === predicate?.question);
  const kind = source?.question_type || "";
  const numeric = ["nps", "rating", "number"].includes(kind);
  const operators = [["answered", t("answered")]];
  if (!["matrix", "ranking"].includes(kind)) {
    if (kind !== "multiple_choice")
      operators.push(["equals", t("equals")], ["not_equals", t("notEquals")]);
    if (["text", "email", "multiple_choice"].includes(kind))
      operators.push(["contains", t("contains")]);
    if (numeric)
      operators.push(["greater_than", t("greater")], ["less_than", t("less")]);
  }
  const min = kind === "nps" ? 0 : source?.validation_rules.min ?? 1;
  const max = kind === "nps" ? 10 : source?.validation_rules.max ?? 5;
  const options = kind === "boolean" ? ["true", "false"] :
    ["rating","nps"].includes(kind) ? Array.from({length:Math.min(101, max - min + 1)}, (_, i) => String(i + min)) :
    source?.options || [];
  const value = String(predicate?.value ?? "");
  const updateValue = (raw: string) => {
    if (!predicate) return;
    change({ ...predicate, value: kind === "boolean" ? raw === "true" :
      numeric && raw !== "" ? Number(raw) : raw });
  };
  return <div className={styles.fields}>
    <label>{sourceLabel}
      <select disabled={!sources.length} value={predicate?.question ?? ""}
        onChange={event => {
          const next = sources.find(q => q.id === Number(event.target.value));
          change(next ? initial(next) : undefined);
        }}>
        {optional && <option value="">{t("always")}</option>}
        {predicate && !source && <option value={predicate.question} disabled>{extra("invalidSource")}</option>}
        {sources.map(q => <option key={q.id} value={q.id}>{q.question_text} · #{q.id}</option>)}
      </select>
    </label>
    {predicate && source && <>
      <label>{t("condition")}
        <select value={predicate.operator} onChange={event => {
          const operator = event.target.value;
          change(operator === "answered" ? {question: source.id, operator} :
            {...predicate, operator, value: predicate.value ?? initial(source).value ?? ""});
        }}>
          {!operators.some(([op]) => op === predicate.operator) && <option disabled value={predicate.operator}>{extra("invalidSource")}</option>}
          {operators.map(([op, label]) => <option key={op} value={op}>{label}</option>)}
        </select>
      </label>
      {predicate.operator !== "answered" && <label>{kind === "boolean" ? t("answer") : t("value")}
        {options.length ? <select value={value} onChange={event => updateValue(event.target.value)}>
          {!options.includes(value) && <option disabled value={value}>{extra("chooseAnswer")}</option>}
          {options.map((v, i) => <option key={i} value={v}>{kind === "boolean" ? t(v === "true" ? "yes" : "no") : v}</option>)}
        </select> : <input type={numeric ? "number" : kind === "date" ? "date" : "text"}
          value={value} onChange={event => updateValue(event.target.value)} />}
      </label>}
    </>}
  </div>;
}

function Tree({ sources, node, change, sourceLabel, depth = 0, room = node ? 64 - countNodes(node) : 64, optional = false }: {
  sources: Question[];
  node?: Condition;
  sourceLabel: string;
  change: (next?: Condition) => void;
  depth?: number;
  room?: number;
  optional?: boolean;
}) {
  const { t } = useTranslation("builderExtras");
  const source = sources.at(-1);
  if (!node || "question" in node) return <>
    <Leaf sources={sources} predicate={node} change={change} optional={optional} sourceLabel={sourceLabel} />
    {node && source && depth === 0 && <button type="button" onClick={() => change({all: [node, initial(source)]})}>{t("addPredicate")}</button>}
  </>;
  const all = "all" in node;
  const children = all ? node.all : node.any;
  const update = (items: Condition[]) => change(items.length ? all ? {all: items} : {any: items} : undefined);
  return <div className={styles.group}>
    <label>{t("match")}
      <select value={all ? "all" : "any"} onChange={e => change(e.target.value === "all" ? {all:children} : {any:children})}>
        <option value="all">{t("matchAll")}</option>
        <option value="any">{t("matchAny")}</option>
      </select>
    </label>
    {children.map((child, i) => <div key={i} className={styles.row}>
      <Tree sources={sources} node={child} depth={depth + 1} room={room} sourceLabel={sourceLabel}
        change={next => update(next ? children.map((item, j) => i === j ? next : item) : children.filter((_, j) => i !== j))} />
      <button type="button" disabled={!optional && !depth && children.length === 1}
        onClick={() => update(children.filter((_, j) => i !== j))}>{t("removeRule")}</button>
    </div>)}
    <div className={styles.actions}>
      {source && <>
        <button type="button" disabled={room < 1} onClick={() => update([...children, initial(source)])}>{t("addPredicate")}</button>
        <button type="button" disabled={depth >= 4 || room < 2}
          onClick={() => update([...children, {any: [initial(source)]}])}>{t("addGroup")}</button>
      </>}
      {optional && <button type="button" onClick={() => change(undefined)}>{t("clearRules")}</button>}
    </div>
  </div>;
}

export default function LogicConditions({ question, earlier, later, rules, update }: {
  question: Question;
  earlier: Question[];
  later: Question[];
  rules: Rules;
  update: (key: keyof Rules, value: Rules[keyof Rules]) => void;
}) {
  const { t } = useTranslation("builderExtras");
  const { t: survey } = useTranslation("survey");
  const firstOnPage = !earlier.some(q => q.section === question.section);
  const routes = rules.routes || [];
  const save = (next: Route[]) => update("routes", next.length ? next : undefined);
  const replace = (i: number, patch: Partial<Route>) => save(routes.map((item, j) => i === j ? {...item, ...patch} : item));
  const current = {...question, validation_rules: rules};
  return <div className={styles.panel}>
    <section>
      <h3>{t("conditionTitle")}</h3>
      <p>{earlier.length ? t("conditionHint") : t("firstQuestion")}</p>
      <Tree sources={earlier} node={rules.display_if} optional sourceLabel={survey("conditional")}
        change={value => update("display_if", value)} />
    </section>
    {(firstOnPage && earlier.length > 0 || rules.page_if) && <section>
      <h3>{t("pageRule")}</h3>
      {firstOnPage && earlier.length > 0 ?
        <Tree sources={earlier} node={rules.page_if} optional sourceLabel={t("ruleSource")}
          change={value => update("page_if", value)} /> :
        <><p role="alert">{t("movePageRule")}</p><button type="button" onClick={() => update("page_if", undefined)}>{t("clearRules")}</button></>}
    </section>}
    <details open={routes.length > 0}>
      <summary>{t("routes")}{routes.length > 0 && " · " + routes.length}</summary>
      <p>{t("routeOrder")}</p>
      {routes.map((route, i) => <div className={styles.row} key={i}>
        <strong>{t("routeNumber", {number: i + 1})}</strong>
        <Tree sources={[...earlier, current]} node={route.when} sourceLabel={t("ruleSource")}
          change={when => when ? replace(i, {when}) : save(routes.filter((_, j) => j !== i))} />
        <label>{t("destination")}
          <select value={route.target} onChange={e => replace(i, {target: e.target.value === "end" ? "end" : Number(e.target.value)})}>
            {route.target !== "end" && !later.some(q => q.id === route.target) && <option disabled value={route.target}>{t("invalidSource")}</option>}
            {later.map(q => <option key={q.id} value={q.id}>{q.question_text} · #{q.id}</option>)}
            <option value="end">{t("finish")}</option>
          </select>
        </label>
        <div className={styles.actions}>
          {i > 0 && <button type="button" onClick={() => {
            const copy = [...routes];
            [copy[i-1],copy[i]] = [copy[i],copy[i-1]];
            save(copy);
          }}>{t("moveEarlier")}</button>}
          <button type="button" onClick={() => save(routes.filter((_, j) => j !== i))}>{t("removeRoute")}</button>
        </div>
      </div>)}
      <button type="button" disabled={routes.length >= 32}
        onClick={() => save([...routes, {when:initial(current), target:later[0]?.id ?? "end"}])}>{t("addRoute")}</button>
    </details>
  </div>;
}
