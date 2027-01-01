import Head from "next/head";
import Link from "next/link";
import { useEffect, useState, FormEvent } from "react";
import { useAuth } from "../hooks/useAuth";
import { useLocale } from "../i18n/LocaleProvider";
import { apiClient, ApiError, SURVEY_API } from "../services/api";
import css from "../styles/Billing.module.css";

const resources = ["submission", "design", "consulting", "sampling"] as const;
type Resource = typeof resources[number];
type Invoice = {
  period: string;
  lines: { resource: Resource; quantity: number; currency: string; total: string; version: number }[];
  balance: Record<string,string>;
  soft_limit_reached: boolean;
};
type Account = {
  can_manage: boolean; can_simulate: boolean; current_period: string;
  plan: string | null; version: number; state: "active" | "trial" | "suspended";
  trial_until: string | null; invoice?: Invoice;
  terms?: { currency:string; zone:string; soft?:number; hard?:number; tax:string; discount:string;
    rounding:string; places:number; rates: Partial<Record<Resource,string>> };
};
const endpoint = SURVEY_API + "/billing/";

export default function Billing() {
  const auth = useAuth();
  const {locale, direction} = useLocale();
  const title = {fa:"اشتراک و صورتحساب",en:"Subscription and billing",fr:"Abonnement et facturation"}[locale];
  return <main dir={direction} lang={locale} className={css.page}>
    <Head><title>{title}</title></Head>
    <header><Link href="/workspace">{{fa:"فضای کاری",en:"Workspace",fr:"Espace de travail"}[locale]}</Link>
      <bdi>{auth.tenant}</bdi></header>
    <h1>{title}</h1>
    {auth.loading ? <progress/> : !auth.authenticated ? <Link href="/login">{{fa:"ورود",en:"Sign in",fr:"Connexion"}[locale]}</Link> :
      !auth.isAdmin || !auth.tenant ? <p role="alert">{{fa:"فقط مدیر سازمان دسترسی دارد.",en:"Organization administrators only.",fr:"Accès réservé aux administrateurs."}[locale]}</p> :
      <Statement key={auth.tenant} tenant={auth.tenant}/>}
  </main>;
}

function Statement({tenant}:{tenant:string}) {
  const {locale} = useLocale();
  const t = (fa:string,en:string,fr:string) => ({fa,en,fr})[locale];
  const labels = {
    submission:t("پاسخ","Response","Réponse"), design:t("طراحی","Design","Conception"),
    consulting:t("مشاوره","Consulting","Conseil"), sampling:t("نمونه‌گیری","Sampling","Échantillonnage"),
    active:t("فعال","Active","Actif"), trial:t("آزمایشی","Trial","Essai"), suspended:t("تعلیق","Suspended","Suspendu")
  };
  const [account, setAccount] = useState<Account>();
  const [month,setMonth] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [busy,setBusy] = useState(true);
  const [error,setError] = useState("");
  const [notice,setNotice] = useState("");
  const headers = {"X-Tenant-ID": tenant};
  const failed = t("بارگذاری صورتحساب ناموفق بود.","Unable to load billing.","Chargement impossible.");
  useEffect(() => {
    let active = true;
    setBusy(true); setError(""); setAccount(undefined);
    apiClient.get<Account>(endpoint + (month ? "?period=" + month : ""), {"X-Tenant-ID":tenant})
      .then(data => {if(active) setAccount(data);})
      .catch(() => {if(active) setError(failed);})
      .finally(() => {if(active) setBusy(false);});
    return () => { active = false; };
  },[month,refresh,tenant,failed]);
  const invoice = account?.invoice;
  const terms = account?.terms;
  const save = async (event:FormEvent<HTMLFormElement>, kind:"plan"|"services"|"simulate") => {
    event.preventDefault();
    if (!account?.can_manage || busy || (kind === "simulate" && !account.can_simulate)) return;
    const form = new FormData(event.currentTarget);
    const read = (k:string) => String(form.get(k) || "").trim();
    setError(""); setNotice("");
    if (kind === "plan" && read("hard") && Number(read("soft")) > Number(read("hard"))) {
      setError(t("هشدار باید کمتر یا برابر سقف باشد.","Alert must not exceed limit.","Le seuil doit être inférieur ou égal au plafond.")); return;
    }
    if (!window.confirm(t("تغییرات برای این سازمان ثبت شود؟","Confirm this change for this organization?","Confirmer cette modification pour cette organisation ?"))) return;
    setBusy(true);
    try {
      if(kind === "plan") {
        const rates = Object.fromEntries(resources.filter(k => read(k)).map(k => [k,read(k)]));
        const updated = await apiClient.put<Account>(endpoint, {
          version:account.version || 0, plan:read("plan"), state:read("state"),
          trial_until:read("state")==="trial" && read("trial_until") ? new Date(read("trial_until")).toISOString() : null,
          terms:{currency:read("currency").toUpperCase(),zone:read("zone"),rates,
            rounding:read("rounding"),places:Number(read("places")),tax:read("tax"),discount:read("discount"),
            soft:read("soft") || undefined,hard:read("hard") || undefined}
        },headers);
        setAccount(updated); setMonth("");
      } else {
        await apiClient.post(endpoint+kind+"/",kind==="services" ?
          {resource:read("resource"),operation:read("operation")} :
          {event:read("event"),amount:read("amount"),currency:read("currency").toUpperCase(),period:invoice?.period,reversal:read("reversal") || undefined},headers);
        setRefresh(v=>v+1);
      }
      setNotice(t("ثبت شد.","Saved.","Enregistré."));
    } catch(e) {
      if(e instanceof ApiError && e.status===403) setAccount(undefined);
      setError(e instanceof ApiError && e.status===409 ? t("تعارض در ثبت، دوباره بارگذاری کنید.","Conflict. Reload and review.","Conflit. Rechargez la page.") :
        t("ثبت نشد. مقادیر و دسترسی را بررسی کنید.","Check your values and permissions.","Vérifiez les valeurs et les droits."));
    } finally {setBusy(false);}
  };
  const submit = <button type="submit" disabled={busy}>{t("ثبت","Save","Enregistrer")}</button>;
  const currency = <label>{t("ارز","Currency","Devise")}<input name="currency" defaultValue={terms?.currency || "IRR"} pattern="[a-zA-Z]{3}" required/></label>;
  const usage = invoice?.lines.reduce((n,l)=>n+(l.resource==="submission"?l.quantity:0),0) || 0;
  const count = (n:number)=>n.toLocaleString(locale);
  const date = account?.trial_until ? new Date(account.trial_until) : null;
  const trial = date && new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16);
  return <div aria-busy={busy}>
    {busy && <progress/>}
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error} <button onClick={()=>setRefresh(v=>v+1)}>{t("بارگذاری مجدد","Reload","Recharger")}</button></p>}
    {account && !account.plan && <p>{t("هنوز اشتراکی تعریف نشده است.","No subscription configured.","Aucun abonnement configuré.")}</p>}
    {invoice && account && terms && <section>
      <header><h2><bdi>{account.plan}</bdi> · {labels[account.state]}</h2>
        <label>{t("دوره","Month","Mois")}<input type="month" value={invoice.period} disabled={busy} onChange={e=>{
          if(/^\d{4}-(0[1-9]|1[0-2])$/.test(e.target.value)){setNotice("");setMonth(e.target.value);}
        }}/></label></header>
      {account.state==="trial" && date && <p>{t("پایان دوره","Trial ends","Fin d’essai")} {date.toLocaleString(locale)}</p>}
      <p>{labels.submission} · {count(usage)} {terms.hard && " / "+count(terms.hard)}</p>
      {terms.hard && <progress aria-label={labels.submission} max={terms.hard} value={usage}/>}
      {invoice.soft_limit_reached && <p role="status">{t("مصرف به آستانه هشدار رسیده است.","Usage alert threshold reached.","Seuil d’alerte atteint.")}</p>}
      <div className={css.scroll}><table>
        <thead><tr><th>{t("خدمت","Service","Service")}</th><th>{t("نسخه","Version","Version")}</th>
          <th>{t("تعداد","Quantity","Quantité")}</th><th>{t("جمع","Total","Total")}</th></tr></thead>
        <tbody>{invoice.lines.map(line=><tr key={[line.resource,line.version,line.currency].join("-")}>
          <td>{labels[line.resource]}</td><td>{count(line.version)}</td><td>{count(line.quantity)}</td>
          <td><bdi dir="ltr">{line.total} {line.currency}</bdi></td></tr>)}</tbody>
      </table></div>
      {!invoice.lines.length && <p>{t("این ماه مصرفی ثبت نشده.","No usage recorded this month.","Aucune consommation ce mois.")}</p>}
      <header><strong>{t("مانده","Balance","Solde")}</strong>
        {Object.entries(invoice.balance).map(([code,total])=><bdi dir="ltr" key={code}>{total} {code}</bdi>)}
        {!Object.keys(invoice.balance).length && <span>{count(0)}</span>}
        <button onClick={()=>window.print()}>{t("چاپ","Print","Imprimer")}</button></header>
    </section>}
    {account?.can_manage && <details key={account.version || 0}>
      <summary>{t("مدیریت اشتراک","Manage subscription","Gérer l’abonnement")}</summary>
      <p>{t("نرخ خالی، آن خدمت را غیرفعال می‌کند. تعلیق، دریافت پاسخ‌ها را متوقف می‌کند.","Blank rates disable services. Suspension stops responses.","Un tarif vide désactive le service. La suspension bloque les réponses.")}</p>
      <form onSubmit={e=>save(e,"plan")}>
        <label>{t("نام طرح","Plan","Offre")}<input required maxLength={64} name="plan" defaultValue={account.plan || ""}/></label>
        <label>{t("وضعیت","Status","Statut")}<select name="state" defaultValue={account.state || "active"}>
          {(["active","trial","suspended"] as const).map(k=><option key={k} value={k}>{labels[k]}</option>)}</select></label>
        <label>{t("پایان آزمایشی (زمان محلی)","Trial end (local)","Fin d’essai (locale)")}<input type="datetime-local" name="trial_until" defaultValue={trial || ""}/></label>
        {currency}
        <label>{t("منطقه زمانی","Time zone","Fuseau horaire")}<input name="zone" required defaultValue={terms?.zone || "UTC"}/></label>
        <label>{t("اعشار","Decimal places","Décimales")}<input type="number" name="places" min={0} max={4} required defaultValue={terms?.places ?? 2}/></label>
        <label>{t("گرد کردن","Rounding","Arrondi")}<select name="rounding" defaultValue={terms?.rounding}>
          <option value="half_up">{t("نیم به بالا","Half up","Demi supérieur")}</option>
          <option value="half_even">{t("نیم به زوج","Half even","Demi au pair")}</option></select></label>
        {(["tax","discount","soft","hard"] as const).map((name,i)=><label key={name}>{[
          t("مالیات ٪","Tax %","Taxe %"),t("تخفیف ٪","Discount %","Remise %"),t("آستانه هشدار","Alert threshold","Seuil"),t("سقف پاسخ","Response limit","Plafond")
        ][i]}<input name={name} type="number" required={i<2} min={i<2?0:1} step={i<2?.0001:1} max={i<2?100:undefined} defaultValue={terms?.[name] ?? (i<2?0:"")}/></label>)}
        {resources.map(k=><label key={k}>{t("نرخ","Rate","Tarif")} · {labels[k]}<input name={k} type="number" min={0} step=".0001" defaultValue={terms?.rates[k] ?? ""}/></label>)}
        {submit}
      </form>
    </details>}
    {account?.can_manage && terms && invoice?.period===account.current_period && resources.slice(1).some(k=>terms.rates[k]!=null) &&
      <details><summary>{t("ثبت مصرف خدمت","Record service usage","Saisir un service")}</summary>
        <form onSubmit={e=>save(e,"services")}>
          <label>{t("خدمت","Service","Service")}<select name="resource">{resources.slice(1).filter(k=>terms.rates[k]!=null).map(k=><option key={k} value={k}>{labels[k]}</option>)}</select></label>
          <label>{t("شناسه یکتای عملیات","Operation ID","Identifiant unique")}<input name="operation" required maxLength={128}/></label>{submit}
        </form></details>}
    {account?.can_manage && account.can_simulate && invoice && <details>
      <summary>{t("ثبت آزمایشی پرداخت و برگشت","Simulate a payment or reversal","Simuler un paiement ou une annulation")}</summary>
      <form onSubmit={e=>save(e,"simulate")}>{currency}
        <label>{t("مبلغ","Amount","Montant")}<input name="amount" type="number" min=".0001" step=".0001" required/></label>
        <label>{t("شناسه رویداد","Event ID","Identifiant")}<input name="event" required maxLength={128}/></label>
        <label>{t("برای برگشت، شناسه پرداخت قبلی","Original payment ID for reversal","Référence à annuler")}<input name="reversal" maxLength={128}/></label>{submit}
      </form></details>}
  </div>;
}
