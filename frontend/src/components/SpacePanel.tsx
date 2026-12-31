import Link from "next/link";
import { useState, useCallback, useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { useAuth, type Membership } from "../hooks/useAuth";
import { apiClient, SURVEY_API } from "../services/api";
import type { Survey } from "../types/survey";
import css from "./SpacePanel.module.css";

const PERMISSION_KEYS = [
  "manage_space",
  "manage_members",
  "edit_surveys",
  "publish_surveys",
  "view_invitations",
  "view_analytics",
  "view_responses",
  "view_identity",
  "export",
  "manage_integrations",
] as const;

type Role = Membership["role"];
export type Space = { id: number; name: string; role: Role };
const endpoint = SURVEY_API + "/spaces/";

export function canEditSpace(canEdit: boolean, spaces: Space[], selected: string) {
  return canEdit && (selected === "all" || selected === "none" || spaces.some(
    space => String(space.id) === selected && (space.role === "editor" || space.role === "admin"),
  ));
}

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
      if (request === sequence.current) {
        setFailed(true);
        setSpaces([]);
      }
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
  const [mode, setMode] = useState<"create" | "rename" | "remove" | "members" | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const active = spaces.find(space => String(space.id) === selected);
  const canManage = canEdit && active?.role === "admin";
  useEffect(() => { setMode(null); }, [selected]);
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
    if (busy || !mode || mode === "members" || (mode !== "create" && !canManage)) return;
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
        {canManage && <button className={css.membersButton} onClick={() => begin("members")}>{t("spacePanel.members")}</button>}
        {canManage && <button onClick={() => begin("rename")}>{t("spacePanel.rename")}</button>}
        {canManage && !totals.get(selected) && <button onClick={() => begin("remove")}>{t("spacePanel.remove")}</button>}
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
    {active && <small>{t("spacePanel.myRole")} · {t(active.role === "admin" ? "spacePanel.admin" : "roles." + active.role)}</small>}
    {mode === "members" && canManage && <SpaceMembers key={active.id} space={active} close={() => begin(null)} />}
    {mode && mode !== "members" && canEdit && (mode === "create" || canManage) && <form className={css.row} onSubmit={event => {event.preventDefault(); void submit();}}>
      {mode === "remove" ? <strong>{t("spacePanel.confirm", { name: active?.name })}</strong> :
        <input autoFocus required disabled={busy} maxLength={80} dir="auto" aria-label={t("spacePanel.name")} placeholder={t("spacePanel.name")} value={name} onChange={event => setName(event.target.value)} />}
      <button className={css.add} disabled={busy || (mode !== "remove" && !name.trim())}>{t("spacePanel." + mode)}</button>
      <button type="button" disabled={busy} onClick={() => begin(null)}>{t("spacePanel.cancel")}</button>
      {error && <span role="alert">{t(mode === "remove" ? "spacePanel.notEmpty" : "spacePanel.failed")}</span>}
    </form>}
  </section>;
}

type Roster = {
  members: {
    username: string;
    role: Role;
    locked: boolean;
    permissions?: Record<string, boolean>;
    effective_permissions?: string[];
  }[];
  candidates: string[];
  org_roles: Record<string, Role>;
};

function SpaceMembers({ space, close }: { space: Space; close: () => void }) {
  const { t } = useTranslation("app");
  const { isAdmin } = useAuth();
  const url = endpoint + space.id + "/members/";
  const [roster, setRoster] = useState<Roster>();
  const [candidate, setCandidate] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [notice, setNotice] = useState("");
  const [retry, setRetry] = useState(0);
  const [permissionUser, setPermissionUser] = useState<string | null>(null);
  const [draft, setDraft] = useState<Record<string, boolean>>({});

  useEffect(() => {
    let current = true;
    setError(false);
    apiClient.get<Roster>(url)
      .then(data => { if (current) setRoster(data); })
      .catch(() => { if (current) setError(true); });
    return () => { current = false; };
  }, [url, retry]);

  const openPermissions = (username: string, permissions: Record<string, boolean> = {}) => {
    setNotice("");
    setDraft(Object.fromEntries(PERMISSION_KEYS.map(key => [key, Boolean(permissions[key])])));
    setPermissionUser(username);
  };

  async function savePermissions(username: string) {
    if (busy) return;
    setBusy(true);
    setError(false);
    setNotice("");
    try {
      const permissions = Object.fromEntries(PERMISSION_KEYS.map(key => [key, Boolean(draft[key])]));
      const updated = await apiClient.post<Roster>(url, { username, role: currentRole(username), permissions });
      setRoster(updated);
      setPermissionUser(null);
      setNotice(t("spacePanel.savedPermissions", { username }));
    } catch { setError(true); }
    finally { setBusy(false); }
  }

  function currentRole(username: string): Role {
    return roster?.members.find(member => member.username === username)?.role ?? "viewer";
  }

  async function save(username: string, role?: Role) {
    if (busy || !username) return;
    if (!role && !window.confirm(t("spacePanel.revokeConfirm", { username, space: space.name }))) return;
    setBusy(true);
    setError(false);
    setNotice("");
    try {
      const updated = await apiClient.post<Roster>(
        role ? url : url + "remove/", role ? { username, role } : { username },
      );
      setRoster(updated);
      if (username === candidate) setCandidate("");
      setNotice(t(role ? "spacePanel.saved" : "spacePanel.revoked", { username }));
    } catch { setError(true); }
    finally { setBusy(false); }
  }

  const roleTitle = (role: Role) => t(role === "admin" ? "spacePanel.admin" : "roles." + role);
  function roles(username: string, currentRole: Role = "viewer") {
    const viewer = roster?.org_roles[username] === "viewer";
    return <select name="role" key={username + currentRole} defaultValue={viewer ? "viewer" : currentRole}
      aria-label={t("spacePanel.role", { username })} disabled={busy || !username}>
      <option value="viewer">{roleTitle("viewer")}</option>
      {!viewer && <option value="editor">{roleTitle("editor")}</option>}
      {!viewer && <option value="admin">{roleTitle("admin")}</option>}
    </select>;
  }
  return <section className={css.members} aria-label={t("spacePanel.members")} aria-busy={busy}>
    <div className={css.row}>
      <strong>{t("spacePanel.members")} · <bdi>{space.name}</bdi></strong>
      <button onClick={close} disabled={busy}>{t("spacePanel.close")}</button>
    </div>
    <p>{t("spacePanel.help")}</p>
    {error && <p role="alert">{t("common.error")} {!roster && <button onClick={() => setRetry(n => n + 1)}>{t("spacePanel.retry")}</button>}</p>}
    {!roster && !error && <p role="status">{t("common.loading")}</p>}
    {roster && <>
      {roster.candidates.length > 0 ? <form className={css.row} onSubmit={event => {
        event.preventDefault();
        void save(candidate, new FormData(event.currentTarget).get("role") as Role);
      }}>
        <select className={css.candidate} required value={candidate} disabled={busy}
          aria-label={t("spacePanel.choose")} onChange={event => setCandidate(event.target.value)}>
          <option value="" disabled>{t("spacePanel.choose")}</option>
          {roster.candidates.map(username => <option key={username} value={username}>{username}</option>)}
        </select>
        {roles(candidate)}
        <button className={css.add} disabled={busy || !candidate}>{t("spacePanel.add")}</button>
      </form> : <p>{t("spacePanel.noCandidates")}</p>}
      {isAdmin && <Link href="/team">{t("surveys.members")}</Link>}
      {notice && <p role="status">{notice}</p>}
      <ul>
        {roster.members.map(({ username, role, locked, permissions, effective_permissions }) => (
          <li key={username}>
            {locked ? <div className={css.row}>
              <strong><bdi>{username}</bdi></strong>
              <span>{roster.org_roles[username] === "admin" ? t("roles.admin") : roleTitle(role)}</span>
              {effective_permissions?.length ? <small>{effective_permissions.join(" · ")}</small> : null}
            </div> : <div className={css.row}>
              <strong><bdi>{username}</bdi></strong>
              {roles(username, role)}
              <button type="submit" form={"member-" + username} disabled={busy}>{t("surveys.save")}</button>
              <button type="button" aria-expanded={permissionUser === username} disabled={busy}
                onClick={() => openPermissions(username, permissions)}>{t("spacePanel.permissions")}</button>
              <button type="button" className={css.revoke} disabled={busy}
                onClick={() => void save(username)}>{t("spacePanel.revoke")}</button>
              {effective_permissions?.length ? <small>{effective_permissions.join(" · ")}</small> : null}
            </div>}
            <form id={"member-" + username} hidden={permissionUser !== username} className={css.row}
              onSubmit={event => { event.preventDefault(); void savePermissions(username); }}>
              <fieldset className={css.row}>
                <legend>{t("spacePanel.permissionsTitle", { username })}</legend>
                {PERMISSION_KEYS.map(key => (
                  <label key={key}>
                    <input type="checkbox" checked={Boolean(draft[key])}
                      onChange={event => setDraft(prev => ({ ...prev, [key]: event.target.checked }))} />
                    {t(`team.permissions.key.${key}`)}
                  </label>
                ))}
              </fieldset>
              <button className={css.add} disabled={busy}>{t("surveys.save")}</button>
            </form>
          </li>
        ))}
      </ul>
    </>}
  </section>;
}
