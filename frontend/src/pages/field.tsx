import * as React from "react";
import { useEffect, useState } from "react";
import Link from "next/link";
import Head from "next/head";
import { useLocale } from "../i18n/LocaleProvider";
import { SurveyRunner } from "../components/SurveyRunner";
import { prepare, pending, enqueue, syncPending, forgetDevice, restorePackage, discardPackage, type FieldSurvey } from "../lib/fieldQueue";
import { cacheFieldShell } from "../lib/fieldShell";

const labels = {
  fa: {
    back:"فضای کاری", title:"گردآوری آفلاین", id:"شناسه پرسشنامه", token:"کد دعوت (اختیاری)", start:"دریافت پرسشنامه",
    note:"فقط از دستگاه شخصی استفاده کنید. پرسشنامه را آنلاین دریافت کنید و تا پایان پاسخ‌گویی این صفحه را باز نگه دارید. پس از ثبت، پاسخ‌ها در مرورگر رمزگذاری می‌شوند. برای ارسال، پیش از انقضا به اینترنت وصل شوید و همگام‌سازی را بزنید.",
    consent:"ذخیره پاسخ روی این دستگاه را می‌پذیرم.", cancel:"انصراف", sync:"همگام‌سازی", remove:"پاک‌سازی دستگاه", queue:"در انتظار ارسال",
    expiry:"مهلت ارسال", saved:"پاسخ رمزگذاری شد و در صف ارسال است.", done:"دریافت پاسخ‌ها تأیید شد.", failed:"عملیات انجام نشد. اتصال، دسترسی آفلاین و فضای ذخیره‌سازی را بررسی کنید.",
    conflict:"ارسال متوقف شد. نسخه تغییر کرده یا مهلت تمام شده است. پاسخ ارسال‌نشده برای بررسی حفظ شد.",
    confirm:"کلید دستگاه و همه پاسخ‌های ارسال‌نشده برای همیشه حذف شوند؟", removed:"کلید و صف حذف شدند.",
  },
  en: {
    back:"Workspace", title:"Offline collection", id:"Survey ID", token:"Invitation token (optional)", start:"Load survey",
    note:"Use a private device. Load the survey online and keep this tab open while answering. Submitted answers are encrypted in this browser. Reconnect and sync before the deadline.",
    consent:"I agree to store responses on this device.", cancel:"Cancel", sync:"Sync", remove:"Forget device", queue:"Pending responses",
    expiry:"Send before", saved:"Response encrypted and queued.", done:"Receipts confirmed.", failed:"Check the connection, offline eligibility and browser storage.",
    conflict:"Sync stopped. The version changed or the ticket expired. The unsent response was retained for review.",
    confirm:"Permanently delete the device key and all unsent responses?", removed:"Device key and queue cleared.",
  },
  fr: {
    back:"Espace de travail", title:"Collecte hors ligne", id:"Identifiant du questionnaire", token:"Code d’invitation (facultatif)", start:"Charger le questionnaire",
    note:"Utilisez un appareil privé. Chargez le questionnaire en ligne et gardez cet onglet ouvert pendant la saisie. Les réponses validées sont chiffrées dans ce navigateur. Reconnectez-vous et synchronisez avant l’échéance.",
    consent:"J’accepte le stockage des réponses sur cet appareil.", cancel:"Annuler", sync:"Synchroniser", remove:"Oublier cet appareil", queue:"Réponses en attente",
    expiry:"Envoyer avant", saved:"Réponse chiffrée en attente.", done:"Réception confirmée.", failed:"Vérifiez la connexion, les droits hors ligne et le stockage du navigateur.",
    conflict:"Synchronisation interrompue. La version a changé ou le ticket a expiré. La réponse est conservée pour vérification.",
    confirm:"Supprimer définitivement la clé et toutes les réponses non envoyées ?", removed:"Clé et réponses supprimées.",
  },
};
const action = "rounded-xl bg-teal-800 px-5 py-2 text-white disabled:opacity-50";
const control = "block w-full rounded-xl border border-slate-300 p-2 mt-1";

export default function Field() {
  const { locale, direction } = useLocale();
  const t = labels[locale];
  const [pack, setPack] = useState<FieldSurvey>();
  const [count, setCount] = useState<number>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    pending().then(async ids => {
      const saved = await restorePackage();
      if (current) { setCount(ids.length); setPack(saved); }
    }).catch(() => {
      if (current) {setCount(0); setError(t.failed);}
    });
    return () => { current = false; };
  },[t]);

  async function work(task: () => Promise<void>, success = "") {
    if (busy) return;
    setBusy(true);
    setNotice("");
    setError("");
    try {
      await task();
      setNotice(success);
    } catch (err) {
      setError((err as {status?:number})?.status === 409 ? t.conflict : t.failed);
    } finally {
      try {setCount((await pending()).length);}
      catch {setError(t.failed);}
      setBusy(false);
    }
  }

  return <main dir={direction} lang={locale} className="min-h-screen bg-slate-50 p-4 text-slate-800">
    <Head><title>{t.title}</title></Head>
    <div className="mx-auto max-w-3xl space-y-5 py-6">
      <Link href="/workspace" className="text-teal-800 underline">{t.back}</Link>
      <h1 className="text-2xl font-bold">{t.title}</h1>
      {notice && <p role="status" className="text-teal-800">{notice}</p>}
      {error && <p role="alert" className="text-red-800">{error}</p>}
      {pack ? <>
        <div className="flex flex-wrap justify-between gap-3">
          <p>{t.expiry} · {new Date(pack.expires).toLocaleString(locale)}</p>
          <button disabled={busy} onClick={() => work(async () => {await discardPackage(); setPack(undefined);})}>{t.cancel}</button>
        </div>
        <SurveyRunner survey={pack.survey} offlineSubmit={async (answers,language) => {
          await work(async () => {
            await enqueue(pack,answers,language);
            setPack(undefined);
          }, t.saved);
        }}/>
      </> : <>
        <form className="rounded-2xl border bg-white p-5" onSubmit={event => {
          event.preventDefault();
          const data = new FormData(event.currentTarget);
          void work(async () => {
            await cacheFieldShell();
            setPack(await prepare(Number(data.get("id")),String(data.get("token")).trim() || undefined));
          });
        }}>
          <fieldset className="space-y-4" disabled={busy || count === undefined}>
            <label className="block">{t.id}<input type="number" name="id" min="1" required className={control}/></label>
            <label className="block">{t.token}<input type="password" name="token" maxLength={255} autoComplete="off" className={control}/></label>
            <p className="leading-7">{t.note}</p>
            <label className="block"><input type="checkbox" required/> {t.consent}</label>
            <button className={action}>{t.start}</button>
          </fieldset>
        </form>
        <div className="flex flex-wrap items-center gap-4 rounded-2xl border bg-white p-5">
          <strong>{t.queue} · {count?.toLocaleString(locale) ?? "—"}</strong>
          <button className={action} disabled={busy || !count} onClick={() => work(syncPending,t.done)}>{t.sync}</button>
          <button className="text-red-800" disabled={busy || count === undefined} onClick={() => {
            if (window.confirm(t.confirm)) void work(forgetDevice,t.removed);
          }}>{t.remove}</button>
        </div>
      </>}
    </div>
  </main>;
}
