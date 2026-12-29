import { useState, useCallback, useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { useAuth } from "../hooks/useAuth";
import { apiClient, SURVEY_API } from "../services/api";
import type { Survey } from "../types/survey";
import css from "./SpacePanel.module.css";

export type Space = { id: number; name: string };
const endpoint = SURVEY_API + "/spaces/";

export function useSpaces() {
  const { authenticated, tenant } = useAuth();
  const [spaces, setSpaces] = useState<Space[]>([]);
  const [failed, setFailed] = useState(false);
  const sequence = useRef(0);
  const reloadSpaces = useCallback(async () => {
    if (!authenticated || !tenant) return;
    const request = ++sequence.current;
    try {
      const result = await apiClient.get<Space[]>(endpoint);
      if (request === sequence.current) {
        setSpaces(result);
        setFailed(false);
      }
    } catch {
      if (request === sequence.current) setFailed(true);
    }
  }, [authenticated, tenant]);
  useEffect(() => {
    void reloadSpaces();
    return () => { sequence.current++; };
  }, [reloadSpaces]);
  return { spaces, reloadSpaces, spacesFailed: failed };
}

type Props = {
  spaces: Space[];
  surveys: Survey[];
  selected: string;
  onSelect: (key: string) => void;
  reloadSpaces: () => Promise<void>;
  failed?: boolean;
};

export default function SpacePanel({ spaces, surveys, selected, onSelect, reloadSpaces, failed }: Props) {
  const { t } = useTranslation("app");
  const { canEdit } = useAuth();
  const [mode, setMode] = useState<"create" | "rename" | "remove" | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const active = spaces.find(space => String(space.id) === selected);
  const totals = new Map<string, number>();
  for (const survey of surveys) {
    const key = String(survey.space ?? "none");
    totals.set(key, (totals.get(key) || 0) + 1);
  }
  const options = [
    { id: "all", name: t("spacePanel.all") },
    { id: "none", name: t("spacePanel.none") },
    ...spaces.map(space => ({ ...space, id: String(space.id) })),
  ];
  function begin(action: typeof mode) {
    setMode(action);
    setError(false);
    setName(action === "rename" ? active?.name || "" : "");
  }
  async function submit() {
    if (busy || !mode || (mode !== "create" && !active)) return;
    setBusy(true);
    setError(false);
    try {
      const data = { name: name.trim() };
      let next = selected;
      if (mode === "create") next = String((await apiClient.post<Space>(endpoint, data)).id);
      else if (mode === "rename") await apiClient.patch(endpoint + selected + "/", data);
      else {
        await apiClient.delete(endpoint + selected + "/");
        next = "all";
      }
      await reloadSpaces();
      begin(null);
      onSelect(next);
    } catch { setError(true); }
    finally { setBusy(false); }
  }
  return <section className={css.panel} aria-label={t("spacePanel.title")}>
    <div className={css.row}>
      <strong>{t("spacePanel.title")}</strong>
      {canEdit && !mode && <>
        {active && <button onClick={() => begin("rename")}>{t("spacePanel.rename")}</button>}
        {active && !totals.get(selected) && <button onClick={() => begin("remove")}>{t("spacePanel.remove")}</button>}
        <button className={css.add} onClick={() => begin("create")}>＋ {t("spacePanel.create")}</button>
      </>}
    </div>
    {failed && <p role="alert">{t("common.error")} <button onClick={reloadSpaces}>{t("spacePanel.retry")}</button></p>}
    <div className={css.list}>
      {options.map(option => <button key={option.id} disabled={busy} aria-pressed={selected === option.id}
        onClick={() => { begin(null); onSelect(option.id); }}>
        <bdi>{option.name}</bdi><span>{option.id === "all" ? surveys.length : totals.get(option.id) || 0}</span>
      </button>)}
    </div>
    {mode && canEdit && <form className={css.row} onSubmit={event => {event.preventDefault(); void submit();}}>
      {mode === "remove" ? <strong>{t("spacePanel.confirm", { name: active?.name })}</strong> :
        <input autoFocus required disabled={busy} maxLength={80} dir="auto" aria-label={t("spacePanel.name")} placeholder={t("spacePanel.name")} value={name} onChange={event => setName(event.target.value)} />}
      <button className={css.add} disabled={busy || (mode !== "remove" && !name.trim())}>{t("spacePanel." + mode)}</button>
      <button type="button" disabled={busy} onClick={() => begin(null)}>{t("spacePanel.cancel")}</button>
      {error && <span role="alert">{t(mode === "remove" ? "spacePanel.notEmpty" : "spacePanel.failed")}</span>}
    </form>}
  </section>;
}
