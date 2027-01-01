import * as React from "react";
import { useEffect, useState } from "react";
import Head from "next/head";
import Link from "next/link";
import { useAuth } from "../hooks/useAuth";
import { useLocale, type Locale } from "../i18n/LocaleProvider";
import { useSpaces, type Space } from "../components/SpacePanel";
import { apiClient, SURVEY_API } from "../services/api";

const labels = {
  en: {
    title: "Survey ownership", back: "Workspace", unowned: "Missing owners", all: "All surveys", search: "Search by title", go: "Search",
    empty: "No surveys found.", prev: "Previous", next: "Next", owner: "New owner", pick: "Select a member", destination: "Destination",
    none: "No eligible members.", keep: "Keep current space", personal: "Personal", reason: "Reason for the audit log", review: "Preview transfer",
    before: "Current", after: "Proposed", missing: "No owner", inactive: "Inactive", expiry: "Preview expires", confirm: "Confirm transfer", cancel: "Cancel", edit: "Edit",
    success: "Ownership updated.", failed: "Request failed. Check your access and try again.", retry: "Retry", loading: "Loading…",
    stale: "The survey changed or the preview expired. Review the transfer again.", unchanged: "Responses, invitation links and report data are preserved.",
    metrics: ["Responses", "Participants", "Active invitations", "Webhooks", "Linked templates", "Scheduled jobs"],
    owner_lacks_space_access: "The new owner cannot edit in this space.", new_owner_is_viewer: "The new owner is a viewer.",
    moving_from_space_to_personal: "Space members may lose access.", moving_between_spaces: "Access will follow the destination space.",
  },
  fa: {
    title: "مدیریت مالکیت پرسشنامه‌ها", back: "فضای کاری", unowned: "بدون مالک فعال", all: "همه پرسشنامه‌ها", search: "جست‌وجوی عنوان", go: "جست‌وجو",
    empty: "پرسشنامه‌ای پیدا نشد.", prev: "قبلی", next: "بعدی", owner: "مالک جدید", pick: "انتخاب عضو", destination: "فضای مقصد",
    none: "عضو واجد شرایطی وجود ندارد.", keep: "حفظ فضای فعلی", personal: "شخصی", reason: "دلیل انتقال برای ثبت در سوابق", review: "پیش‌نمایش انتقال",
    before: "فعلی", after: "پیشنهادی", missing: "بدون مالک", inactive: "غیرفعال", expiry: "اعتبار پیش‌نمایش تا", confirm: "تأیید انتقال", cancel: "انصراف", edit: "ویرایش",
    success: "مالکیت به‌روزرسانی شد.", failed: "درخواست انجام نشد. دسترسی خود را بررسی و دوباره تلاش کنید.", retry: "تلاش دوباره", loading: "در حال دریافت…",
    stale: "اطلاعات تغییر کرده یا پیش‌نمایش منقضی شده است. انتقال را دوباره بررسی کنید.", unchanged: "پاسخ‌ها، لینک‌های دعوت و داده‌های گزارش حفظ می‌شوند.",
    metrics: ["پاسخ‌ها", "شرکت‌کنندگان", "دعوت‌های فعال", "وب‌هوک‌ها", "قالب‌های مرتبط", "کارهای زمان‌بندی‌شده"],
    owner_lacks_space_access: "مالک جدید در این فضا دسترسی ویرایش ندارد.", new_owner_is_viewer: "مالک جدید فقط دسترسی مشاهده دارد.",
    moving_from_space_to_personal: "ممکن است اعضای فضا دسترسی خود را از دست بدهند.", moving_between_spaces: "دسترسی‌ها تابع فضای مقصد خواهند بود.",
  },
  fr: {
    title: "Propriété des questionnaires", back: "Espace de travail", unowned: "Sans propriétaire actif", all: "Tous les questionnaires", search: "Rechercher un titre", go: "Rechercher",
    empty: "Aucun questionnaire trouvé.", prev: "Précédent", next: "Suivant", owner: "Nouveau propriétaire", pick: "Choisir un membre", destination: "Destination",
    none: "Aucun membre admissible.", keep: "Conserver cet espace", personal: "Personnel", reason: "Motif pour le journal d’audit", review: "Vérifier le transfert",
    before: "Actuel", after: "Proposé", missing: "Sans propriétaire", inactive: "Inactif", expiry: "Expiration de l’aperçu", confirm: "Confirmer le transfert", cancel: "Annuler", edit: "Modifier",
    success: "Propriété mise à jour.", failed: "Échec de la demande. Vérifiez vos droits et réessayez.", retry: "Réessayer", loading: "Chargement…",
    stale: "Le questionnaire a changé ou l’aperçu a expiré. Vérifiez à nouveau le transfert.", unchanged: "Les réponses, les liens d’invitation et les données des rapports sont conservés.",
    metrics: ["Réponses", "Participants", "Invitations actives", "Webhooks", "Modèles liés", "Tâches planifiées"],
    owner_lacks_space_access: "Le nouveau propriétaire ne peut pas modifier ce questionnaire dans cet espace.", new_owner_is_viewer: "Le nouveau propriétaire est lecteur.",
    moving_from_space_to_personal: "Les membres de cet espace pourraient perdre leur accès.", moving_between_spaces: "Les droits de l’espace de destination s’appliqueront.",
  },
};
const metrics = ["submission_count", "participant_count", "invitation_links_active", "webhook_count", "template_links", "scheduled_jobs"] as const;
type Row = { id: number; title: string; space: number | Pick<Space,"id"|"name"> | null };
type Candidate = { user_id: number; username: string };
type Preview = {
  survey: { current_owner: (Candidate & { active: boolean }) | null; space: { name: string } | null };
  change: { new_owner: Candidate; new_space: { name: string } | "personal" };
  impact: Record<typeof metrics[number], number>;
  warnings: ("owner_lacks_space_access" | "new_owner_is_viewer" | "moving_from_space_to_personal" | "moving_between_spaces")[];
  preview_expires_at: string;
  version: string;
};
const base = SURVEY_API + "/surveys/";
const field = "block w-full rounded-xl border border-slate-300 bg-white px-3 py-2 mt-1";
const action = "rounded-xl bg-teal-800 px-5 py-2 text-white disabled:opacity-50";
const secondary = "rounded-xl border border-slate-300 px-4 py-2 disabled:opacity-50";

export default function Ownership() {
  const { tenant, isAdmin } = useAuth();
  const { locale, direction } = useLocale();
  const t = labels[locale];
  return <main dir={direction} lang={locale} className="min-h-screen bg-slate-50 px-4 py-10 text-slate-800">
    <Head><title>{t.title}</title></Head>
    <div className="mx-auto max-w-3xl space-y-6">
      <Link href="/workspace" className="text-teal-800 underline">{t.back}</Link>
      <h1 className="text-2xl font-bold">{t.title}</h1>
      {tenant && isAdmin && <Registry key={tenant} tenant={tenant} locale={locale} />}
    </div>
  </main>;
}

type Context = { tenant: string; locale: Locale };
function Registry({ tenant, locale }: Context) {
  const t = labels[locale];
  const { spaces } = useSpaces();
  const [selected, select] = useState<Row>();
  const [query, update] = useState({ all: false, page: 1, search: "" });
  const [term, setTerm] = useState("");
  const [list, setList] = useState<{results: Row[]; count: number}>();
  const [error, setError] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (selected) return;
    let current = true;
    setList(undefined);
    setError(false);
    const url = query.all ? base : base + "unowned/?page=" + query.page + "&search=" + encodeURIComponent(query.search);
    apiClient.get<Row[] | {results: Row[]; count: number}>(url, {"X-Tenant-ID": tenant}).then(data => {
      if (!current) return;
      if (query.all) {
        const rows = (Array.isArray(data) ? data : data.results).filter(row => row.title.toLocaleLowerCase(locale).includes(query.search.toLocaleLowerCase(locale)));
        setList({ count: rows.length, results: rows.slice((query.page - 1)*20, query.page*20) });
      } else if (!Array.isArray(data)) setList(data);
    }).catch(() => current && setError(true));
    return () => { current = false; };
  }, [query, selected, tenant, locale]);
  if (selected) return <Assignment tenant={tenant} locale={locale} row={selected} spaces={spaces} close={username => {
    select(undefined);
    if (username) {
      setNotice(t.success + " " + selected.title + " · " + username);
      update({...query, page: 1});
    }
  }}/>;
  return <>
    {notice && <p role="status" className="text-teal-800">{notice}</p>}
    <div className="flex flex-wrap gap-2">
      {[false,true].map(all => <button key={String(all)} aria-pressed={query.all === all} className={query.all === all ? action : secondary}
        onClick={() => {update({all, page: 1, search: ""}); setTerm(""); setNotice("");}}>{all ? t.all : t.unowned}</button>)}
    </div>
    <form className="flex items-center gap-2" onSubmit={e => {e.preventDefault(); update({...query, page: 1, search: term.trim()});}}>
      <input className={field + " min-w-0"} type="search" maxLength={320} aria-label={t.search} placeholder={t.search} value={term} onChange={e => setTerm(e.target.value)} />
      <button className={secondary}>{t.go}</button>
    </form>
    {error ? <p role="alert">{t.failed} <button onClick={() => update({...query})}>{t.retry}</button></p> : !list ? <p role="status">{t.loading}</p> :
      !list.count ? <p>{t.empty}</p> : <>
      <ul className="divide-y rounded-2xl border bg-white">{list.results.map(row => <li key={row.id}>
        <button className="flex w-full flex-wrap items-center justify-between gap-2 p-4 text-start hover:bg-teal-50" onClick={() => {select(row); setNotice("");}}>
          <bdi className="break-all font-semibold">{row.title} · #{row.id}</bdi>
          <span>{typeof row.space === "number" ? spaces.find(s => s.id === row.space)?.name ?? "#" + row.space : row.space?.name ?? t.personal}</span>
        </button>
      </li>)}</ul>
      {list.count > 20 && <div className="flex items-center justify-between">
        <button className={secondary} disabled={query.page === 1} onClick={() => update({...query,page:query.page-1})}>{t.prev}</button>
        <bdi>{query.page} / {Math.ceil(list.count/20)}</bdi>
        <button className={secondary} disabled={query.page*20 >= list.count} onClick={() => update({...query,page:query.page+1})}>{t.next}</button>
      </div>}
    </>}
  </>;
}

function Assignment({ tenant, locale, row, spaces, close }: Context & {row: Row; spaces: Space[]; close: (username?: string) => void}) {
  const t = labels[locale];
  const [members, setMembers] = useState<Candidate[]>();
  const [owner, setOwner] = useState("");
  const [space, setSpace] = useState("");
  const [reason, setReason] = useState("");
  const [preview, setPreview] = useState<Preview>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const url = base + row.id + "/";
  useEffect(() => {
    let current = true;
    apiClient.get<{ candidates: Candidate[] }>(url + "owner-candidates/", {"X-Tenant-ID": tenant})
      .then(data => current && setMembers(data.candidates)).catch(() => current && setError(t.failed));
    return () => { current = false; };
  }, [url, tenant, t]);
  async function submit(commit: boolean) {
    if (!owner || !reason.trim() || busy || (commit && !preview)) return;
    const body = { owner: {user_id: Number(owner)}, reason: reason.trim(),
      ...(space ? {space: space === "personal" ? null : {id: Number(space)}} : {}) };
    setBusy(true);
    setError("");
    const headers = {"X-Tenant-ID": tenant};
    try {
      if (commit && preview) {
        await apiClient.post(url + "ownership/commit/", {...body, version: preview.version}, headers);
        close(preview.change.new_owner.username);
      } else setPreview(await apiClient.post<Preview>(url + "ownership/preview/", body, headers));
    } catch (err) {
      setPreview(undefined);
      setError([409,410].includes((err as {status?:number})?.status ?? 0) ? t.stale : t.failed);
    } finally { setBusy(false); }
  }
  const current = preview?.survey.current_owner;
  return <section className="space-y-5 break-words rounded-2xl border bg-white p-5">
    <h2 className="text-xl font-bold"><bdi>{row.title} · #{row.id}</bdi></h2>
    {error && <p role="alert" className="text-red-800">{error}</p>}
    {preview ? <>
      <p>{t.before} · <bdi>{current?.username ?? t.missing}</bdi> {current && !current.active && t.inactive} · {preview.survey.space?.name ?? t.personal}</p>
      <p className="font-bold">{t.after} · <bdi>{preview.change.new_owner.username}</bdi> · {preview.change.new_space === "personal" ? t.personal : preview.change.new_space.name}</p>
      <p>{t.reason} · <bdi>{reason.trim()}</bdi></p>
      <dl className="grid grid-cols-2 gap-3 rounded-xl bg-slate-50 p-4 sm:grid-cols-3">{metrics.map((key,i) =>
        <div key={key}><dt>{t.metrics[i]}</dt><dd className="font-bold">{preview.impact[key].toLocaleString(locale)}</dd></div>)}</dl>
      <p>{t.unchanged}</p>
      {preview.warnings.map(code => <p key={code} role="alert" className="rounded-xl bg-amber-50 p-3 text-amber-900">{t[code] ?? code}</p>)}
      <p>{t.expiry} · {new Date(preview.preview_expires_at).toLocaleString(locale)}</p>
      <button className={action} disabled={busy} onClick={() => submit(true)}>{t.confirm}</button>{" "}
      <button className={secondary} disabled={busy} onClick={() => setPreview(undefined)}>{t.edit}</button>
    </> : !members ? !error && <p role="status">{t.loading}</p> : !members.length ? <p>{t.none}</p> :
      <form onSubmit={e => { e.preventDefault(); void submit(false); }}>
        <fieldset disabled={busy} className="min-w-0 space-y-4">
          <label className="block">{t.owner}<select className={field} required value={owner} onChange={e => setOwner(e.target.value)}>
            <option value="">{t.pick}</option>{members.map(m => <option key={m.user_id} value={m.user_id}>{m.username} · #{m.user_id}</option>)}
          </select></label>
          <label className="block">{t.destination}<select className={field} value={space} onChange={e => setSpace(e.target.value)}>
            <option value="">{t.keep}</option><option value="personal">{t.personal}</option>
            {spaces.filter(s => s.role !== "viewer").map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select></label>
          <label className="block">{t.reason}<textarea required maxLength={500} className={field} value={reason} onChange={e => setReason(e.target.value)} /></label>
          <button className={action} disabled={!owner || !reason.trim()}>{t.review}</button>
        </fieldset>
      </form>}
    <button className={secondary} disabled={busy} onClick={() => close()}>{t.cancel}</button>
  </section>;
}
