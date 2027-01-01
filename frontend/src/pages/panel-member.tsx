import Head from "next/head";
import React, { FormEvent, useState } from "react";
import { useLocale } from "../i18n/LocaleProvider";
import { apiClient, SURVEY_API } from "../services/api";
import {
  Fields,
  dictionary,
  emptyPair,
  usePanelText,
} from "../components/PanelUI";
import css from "../components/PanelUI.module.css";

export default function PanelMember() {
  const t = usePanelText();
  const { direction, locale } = useLocale();
  const [mode, setMode] = useState("join");
  const [rows, setRows] = useState([emptyPair()]);
  const [error, setError] = useState(false);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const label = t(
    "عضویت در پنل پژوهش",
    "Research panel membership",
    "Participation au panel de recherche",
  );
  const join = mode === "join",
    leave = mode === "opt_out";
  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (busy) return;
    const data = new FormData(e.currentTarget);
    const profile = dictionary(rows);
    if (!profile && !leave) {
      setError(true);
      return;
    }
    setBusy(true);
    setError(false);
    try {
      await apiClient.request(
        SURVEY_API + "/panel/self/",
        "POST",
        {
          member_token: String(data.get("token")).trim(),
          action: mode,
          ...(!leave && { profile }),
          ...(join && {
            consent: data.has("agree"),
            consent_version: String(data.get("version")).trim(),
          }),
        },
        true,
      );
      setRows([emptyPair()]);
      setDone(true);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <main className={css.page} dir={direction} lang={locale}>
      <Head>
        <title>{label}</title>
        <meta name="robots" content="noindex,nofollow" />
      </Head>
      <section className={css.single}>
        <h1>{label}</h1>
        {done ? (
          <p role="status">
            {leave
              ? t(
                  "عضویت لغو شد.",
                  "Membership ended.",
                  "Participation terminée.",
                )
              : t(
                  "اطلاعات شما ثبت شد. کد شخصی را برای مدیریت عضویت نگه دارید.",
                  "Saved. Keep your code to manage your membership.",
                  "Enregistré. Conservez votre code pour gérer votre participation.",
                )}
          </p>
        ) : (
          <form onSubmit={submit}>
            <fieldset disabled={busy}>
              <label>
                {t("درخواست", "Action", "Action")}
                <select
                  value={mode}
                  onChange={(e) => {
                    setMode(e.target.value);
                    setError(false);
                  }}
                >
                  <option value="join">
                    {t("عضویت", "Join", "Participer")}
                  </option>
                  <option value="profile">
                    {t(
                      "جایگزینی پروفایل",
                      "Replace profile",
                      "Remplacer le profil",
                    )}
                  </option>
                  <option value="opt_out">
                    {t("لغو عضویت", "Opt out", "Se désinscrire")}
                  </option>
                </select>
              </label>
              <label>
                {t("کد شخصی", "Private code", "Code personnel")}
                <input
                  name="token"
                  type="password"
                  autoComplete="off"
                  dir="ltr"
                  required
                  maxLength={128}
                />
              </label>
              {join && (
                <label>
                  {t(
                    "نسخهٔ رضایت‌نامهٔ دریافتی",
                    "Consent version in your invitation",
                    "Version du consentement reçu",
                  )}
                  <input name="version" required maxLength={100} dir="auto" />
                </label>
              )}
              {!leave && (
                <>
                  {!join && (
                    <p>
                      {t(
                        "همهٔ ویژگی‌های قبلی با این فهرست جایگزین می‌شوند.",
                        "This list replaces all previous attributes.",
                        "Cette liste remplacera tous les attributs précédents.",
                      )}
                    </p>
                  )}
                  <Fields
                    caption={t(
                      "ویژگی‌های اختیاری برای نمونه‌گیری",
                      "Optional attributes for sampling",
                      "Attributs facultatifs pour l’échantillonnage",
                    )}
                    rows={rows}
                    onChange={setRows}
                  />
                </>
              )}
              <label key={mode} className={css.check}>
                <input type="checkbox" name="agree" required />
                {join
                  ? t(
                      "رضایت‌نامهٔ ارسالی را خواندم و با عضویت و دریافت دعوت‌های پژوهشی موافقم.",
                      "I have read the consent document provided and agree to join and receive research invitations.",
                      "J’ai lu le document de consentement fourni et j’accepte de participer et de recevoir des invitations.",
                    )
                  : leave
                    ? t(
                        "لغو عضویت، پاک شدن پروفایل و غیرفعال شدن لینک‌های ناتمام را تأیید می‌کنم.",
                        "End my membership, clear my profile and revoke unfinished links.",
                        "Mettre fin à ma participation, supprimer mon profil et révoquer mes liens en cours.",
                      )
                    : t(
                        "جایگزینی کامل پروفایل را تأیید می‌کنم.",
                        "Replace my entire profile.",
                        "Remplacer mon profil en entier.",
                      )}
              </label>
              {error && (
                <p role="alert">
                  {t(
                    "کد، نسخهٔ رضایت‌نامه و ویژگی‌های غیرتکراری را بررسی کنید. این درخواست باید برای وضعیت عضویت شما معتبر باشد.",
                    "Check your code, consent version and unique attributes. This action must be valid for your membership.",
                    "Vérifiez le code, la version et les attributs uniques. L’action doit être compatible avec votre statut.",
                  )}
                </p>
              )}
              <button type="submit">
                {t("ثبت درخواست", "Confirm", "Confirmer")}
              </button>
            </fieldset>
          </form>
        )}
      </section>
    </main>
  );
}
