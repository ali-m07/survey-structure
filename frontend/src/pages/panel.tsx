import React, { useEffect, useState } from "react";
import { useAuth } from "../hooks/useAuth";
import { useLocale } from "../i18n/LocaleProvider";
import { apiClient, SURVEY_API } from "../services/api";
import {
  Fields,
  dictionary,
  emptyPair,
  Secret,
  usePanelText,
} from "../components/PanelUI";
import css from "../components/PanelUI.module.css";

const base = SURVEY_API + "/panel/";
const members = base + "members/";
type Row = {
  id: number;
  email: string;
  suspended: boolean;
  consented_at: string | null;
  opted_out_at: string | null;
};
type Detail = Row & {
  consent_version: string;
  profile: Record<string, string>;
  points: number;
  participations: number;
  ledger: {
    id: number;
    amount: number;
    invitation_id: number | null;
    reversal_of_id: number | null;
    reason: string;
    created_at: string;
  }[];
  history: {
    id: number;
    participant__survey_id: number;
    stratum: string;
    participant__invited_at: string | null;
    participant__completed_at: string | null;
    participant__revoked_at: string | null;
    participant__started_at: string | null;
  }[];
};
type Survey = { id: number; title: string; status: string };
type Invitation = { member_id: number; participant_id: number; token: string };

export default function Panel() {
  const { tenant, authenticated, loading } = useAuth();
  return authenticated && !loading ? <Manager key={tenant} /> : null;
}

function Manager() {
  const t = usePanelText();
  const { locale, direction } = useLocale();
  const [rows, setRows] = useState<Row[]>([]);
  const [surveys, setSurveys] = useState<Survey[]>([]);
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState(false);
  const [ready, setReady] = useState(false);
  const [tab, setTab] = useState("list");
  const [member, setMember] = useState<Detail>();
  const [secret, setSecret] = useState<{
    email: string;
    version: string;
    token: string;
  }>();
  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError(false);
    try {
      await fn();
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }
  async function load() {
    const all: Row[] = [];
    for (;;) {
      const batch = await apiClient.get<Row[]>(
        members + "?after=" + (all[all.length - 1]?.id || 0),
      );
      all.push(...batch);
      if (batch.length < 100) break;
    }
    setRows(all);
    setReady(true);
    const data = await apiClient.get<Survey[] | { results: Survey[] }>(
      SURVEY_API + "/surveys/",
    );
    setSurveys(
      (Array.isArray(data) ? data : data.results).filter(
        (s) => s.status === "active",
      ),
    );
  }
  useEffect(() => {
    void run(load);
  }, []);
  const status = (m: Row) =>
    m.opted_out_at
      ? t("خارج شده", "Opted out", "Désinscrit")
      : m.suspended
        ? t("معلق", "Suspended", "Suspendu")
        : m.consented_at
          ? t("فعال", "Active", "Actif")
          : t("منتظر رضایت", "Pending consent", "En attente");
  const filtered = rows.filter(
    (r) =>
      r.email.includes(search.trim().toLowerCase()) ||
      String(r.id) === search.trim(),
  );
  const tabs = {
    list: t("اعضا", "Members", "Membres"),
    invite: t("دعوت عضو", "Invite member", "Inviter"),
    sample: t("نمونه‌گیری", "Sampling", "Échantillonnage"),
  };
  return (
    <main className={css.page} lang={locale} dir={direction}>
      <h1>{t("پنل پژوهش", "Research panel", "Panel de recherche")}</h1>
      <nav>
        {Object.entries(tabs).map(([id, label]) => (
          <button
            key={id}
            disabled={busy || !ready}
            aria-pressed={tab === id}
            className={tab !== id ? css.ghost : ""}
            onClick={() => {
              setTab(id);
              setError(false);
            }}
          >
            {label}
          </button>
        ))}
      </nav>
      {busy && (
        <p role="status">{t("در حال پردازش…", "Working…", "Chargement…")}</p>
      )}
      {error && (
        <p role="alert">
          {t(
            "درخواست انجام نشد. دسترسی‌ها، داده‌ها و وضعیت فعلی را بررسی کنید.",
            "Request failed. Check permissions, input and current status.",
            "Échec de la demande. Vérifiez vos droits, les données et le statut.",
          )}{" "}
          <button disabled={busy} onClick={() => void run(load)}>
            {t("بازخوانی", "Reload", "Actualiser")}
          </button>
        </p>
      )}
      {ready && (
        <>
          <div hidden={tab !== "invite"}>
            <section className={css.single}>
              {secret ? (
                <>
                  <h2 dir="ltr">{secret.email}</h2>
                  <p>
                    {t(
                      "کد فقط یک بار نمایش داده می‌شود. لینک، کد و رضایت‌نامه را خصوصی ارسال کنید. نسخه",
                      "Shown once. Send the link, code and consent document privately. Version",
                      "Affichage unique. Transmettez le lien, le code et le consentement en privé. Version",
                    )}{" "}
                    <bdi>{secret.version}</bdi>
                  </p>
                  <Secret
                    label={t(
                      "لینک عضویت",
                      "Membership link",
                      "Lien d’adhésion",
                    )}
                    value={window.location.origin + "/panel-member"}
                  />
                  <Secret
                    label={t("کد شخصی", "Private code", "Code personnel")}
                    value={secret.token}
                  />
                  <button onClick={() => setSecret(undefined)}>
                    {t(
                      "کد را ذخیره کردم",
                      "I saved the code",
                      "Code enregistré",
                    )}
                  </button>
                </>
              ) : (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    const data = new FormData(e.currentTarget);
                    const email = String(data.get("email")).trim(),
                      version = String(data.get("version")).trim();
                    void run(async () => {
                      const result = await apiClient.post<{
                        id: number;
                        member_token: string;
                      }>(members, { email, consent_version: version });
                      setSecret({ email, version, token: result.member_token });
                      setRows((prev) => [
                        ...prev,
                        {
                          id: result.id,
                          email: email.toLowerCase(),
                          consented_at: null,
                          opted_out_at: null,
                          suspended: false,
                        },
                      ]);
                    });
                  }}
                >
                  <fieldset disabled={busy}>
                    <label>
                      {t("ایمیل", "Email", "E-mail")}
                      <input
                        type="email"
                        name="email"
                        required
                        maxLength={254}
                        dir="ltr"
                      />
                    </label>
                    <label>
                      {t(
                        "نسخهٔ رضایت‌نامه",
                        "Consent version",
                        "Version du consentement",
                      )}
                      <input name="version" required maxLength={100} />
                    </label>
                    <button>
                      {t(
                        "ساخت کد خصوصی",
                        "Create private code",
                        "Créer un code privé",
                      )}
                    </button>
                  </fieldset>
                </form>
              )}
            </section>
          </div>
          <div hidden={tab !== "sample"}>
            <Sampler surveys={surveys} rows={rows} />
          </div>
          {tab === "list" && (
            <div className={css.grid}>
              <section>
                <label>
                  {tabs.list} · {filtered.length}
                  <input
                    type="search"
                    placeholder={t(
                      "ایمیل یا شناسه",
                      "Email or ID",
                      "E-mail ou identifiant",
                    )}
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                </label>
                <button
                  disabled={busy}
                  className={css.ghost}
                  onClick={() =>
                    void run(async () => {
                      setMember(undefined);
                      await load();
                    })
                  }
                >
                  {t("بازخوانی", "Reload", "Actualiser")}
                </button>
                <div className={css.scroll}>
                  {filtered.map((row) => (
                    <button
                      disabled={busy}
                      className={css.item}
                      aria-pressed={member?.id === row.id}
                      key={row.id}
                      onClick={() =>
                        void run(async () => {
                          setMember(undefined);
                          setMember(
                            await apiClient.get<Detail>(members + row.id + "/"),
                          );
                        })
                      }
                    >
                      <bdi>{row.email}</bdi>
                      <small>{status(row)}</small>
                    </button>
                  ))}
                </div>
              </section>
              <section>
                {member ? (
                  <Profile
                    key={member.id}
                    m={member}
                    busy={busy}
                    status={status(member)}
                    save={(body) =>
                      void run(async () => {
                        const url = members + member.id + "/";
                        let updated: Detail;
                        if ("suspended" in body)
                          updated = await apiClient.patch<Detail>(url, body);
                        else {
                          await apiClient.post(url + "points/", body);
                          updated = await apiClient.get<Detail>(url);
                        }
                        setMember(updated);
                        setRows((prev) =>
                          prev.map((row) =>
                            row.id === updated.id ? updated : row,
                          ),
                        );
                      })
                    }
                  />
                ) : (
                  <p>
                    {rows.length
                      ? t(
                          "یک عضو را انتخاب کنید.",
                          "Select a member.",
                          "Sélectionnez un membre.",
                        )
                      : t(
                          "برای شروع عضوی دعوت کنید.",
                          "Invite a member to start.",
                          "Invitez un premier membre.",
                        )}
                  </p>
                )}
              </section>
            </div>
          )}
        </>
      )}
    </main>
  );
}

function Profile({
  m,
  status,
  busy,
  save,
}: {
  m: Detail;
  status: string;
  busy: boolean;
  save: (body: Record<string, unknown>) => void;
}) {
  const t = usePanelText();
  const { locale } = useLocale();
  const [action, setAction] = useState("");
  useEffect(() => setAction(""), [m]);
  const date = (v: string | null) =>
    v ? new Date(v).toLocaleString(locale) : "—";
  const awards = m.history.filter(
    (h) =>
      m.consented_at &&
      !m.opted_out_at &&
      !m.suspended &&
      h.participant__completed_at &&
      !h.participant__revoked_at &&
      !m.ledger.some((l) => l.invitation_id === h.id),
  );
  const reversals = m.ledger.filter(
    (l) => l.amount > 0 && !m.ledger.some((r) => r.reversal_of_id === l.id),
  );
  return (
    <>
      <h2>
        <bdi>{m.email}</bdi> · {status}
      </h2>
      <p>
        {t("رضایت", "Consent", "Consentement")} {m.consent_version} ·{" "}
        {date(m.consented_at)}
      </p>
      <p>
        {t("مشارکت", "Participations", "Participations")} {m.participations} ·{" "}
        {t("امتیاز", "Points", "Points")} {m.points}
      </p>
      {Object.entries(m.profile).map(([key, value]) => (
        <p key={key}>
          <bdi>{key}</bdi> · <bdi>{value}</bdi>
        </p>
      ))}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const data = new FormData(e.currentTarget);
          const reason = String(data.get("reason")).trim();
          const [mode, id] = action.split("-");
          if (reason && action)
            save({
              reason,
              ...(mode === "state"
                ? { suspended: !m.suspended }
                : mode === "award"
                  ? {
                      invitation_id: Number(id),
                      amount: Number(data.get("amount")),
                    }
                  : { reversal_of: Number(id) }),
            });
        }}
      >
        <fieldset disabled={busy}>
          <label>
            {t("مدیریت عضو", "Manage member", "Gérer le membre")}
            <select
              required
              value={action}
              onChange={(e) => setAction(e.target.value)}
            >
              <option value="">—</option>
              {!m.opted_out_at && (
                <option value="state">
                  {m.suspended
                    ? t("فعال‌سازی", "Resume", "Réactiver")
                    : t(
                        "تعلیق و لغو دعوت‌های ناتمام",
                        "Suspend and revoke unfinished invitations",
                        "Suspendre et révoquer les invitations en cours",
                      )}
                </option>
              )}
              {awards.map((h) => (
                <option key={h.id} value={"award-" + h.id}>
                  {t(
                    "امتیاز به دعوت",
                    "Award invitation",
                    "Créditer l’invitation",
                  )}{" "}
                  #{h.id}
                </option>
              ))}
              {reversals.map((l) => (
                <option key={l.id} value={"reverse-" + l.id}>
                  {t("برگشت امتیاز", "Reverse award", "Annuler le crédit")} #
                  {l.id} ({l.amount})
                </option>
              ))}
            </select>
          </label>
          {action && (
            <div key={action}>
              {action.startsWith("award-") && (
                <label>
                  {t("امتیاز", "Points", "Points")}
                  <input
                    required
                    name="amount"
                    type="number"
                    min={1}
                    max={100000}
                  />
                </label>
              )}
              <label>
                {t("دلیل", "Reason", "Motif")}
                <input
                  name="reason"
                  required
                  maxLength={255}
                  pattern=".*\S.*"
                />
              </label>
              <button>{t("تأیید", "Confirm", "Confirmer")}</button>
            </div>
          )}
        </fieldset>
      </form>
      <h3>
        {t("دعوت‌ها", "Invitations", "Invitations")} · {m.history.length}
      </h3>
      {m.history.map((h) => (
        <p key={h.id}>
          #{h.id} · {t("پرسشنامه", "Survey", "Questionnaire")} #
          {h.participant__survey_id} · {h.stratum} ·{" "}
          {h.participant__revoked_at
            ? t("لغو", "Revoked", "Révoquée")
            : h.participant__completed_at
              ? t("تکمیل", "Completed", "Terminée")
              : h.participant__started_at
                ? t("شروع", "Started", "Commencée")
                : t("دعوت", "Invited", "Invitation")}{" "}
          ·{" "}
          {date(
            h.participant__revoked_at ||
              h.participant__completed_at ||
              h.participant__started_at ||
              h.participant__invited_at,
          )}
        </p>
      ))}
      <h3>
        {t("گردش امتیاز", "Points ledger", "Historique des points")} ·{" "}
        {m.ledger.length}
      </h3>
      {m.ledger.map((l) => (
        <p key={l.id}>
          #{l.id} · <bdi>{l.amount}</bdi> ·{" "}
          {l.reversal_of_id
            ? t("برگشت", "Reversal", "Annulation")
            : t("دعوت", "Invitation", "Invitation")}{" "}
          #{l.reversal_of_id || l.invitation_id} · {l.reason} ·{" "}
          {date(l.created_at)}
        </p>
      ))}
    </>
  );
}

function Sampler({ surveys, rows }: { surveys: Survey[]; rows: Row[] }) {
  const t = usePanelText();
  const [survey, setSurvey] = useState("");
  const [screen, setScreen] = useState([emptyPair()]);
  const [field, setField] = useState("");
  const [count, setCount] = useState("1");
  const [groups, setGroups] = useState([emptyPair()]);
  const [available, setAvailable] = useState<Record<string, number>>();
  const [invites, setInvites] = useState<Invitation[]>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const raw = dictionary(groups, true);
  const quotas: Record<string, number> = field.trim()
    ? Object.fromEntries(
        Object.entries(raw || {}).map(([k, v]) => [k, Number(v)]),
      )
    : { all: Number(count) };
  async function sample(preview: boolean) {
    const filter = dictionary(screen);
    if (
      !filter ||
      !Object.keys(quotas).length ||
      Object.values(quotas).reduce((a, b) => a + b, 0) > 5000
    ) {
      setError(true);
      return;
    }
    const url = base + "surveys/" + survey + "/sample/";
    const body = {
      preview,
      screen: filter,
      field: field.trim() || null,
      quotas,
    };
    setBusy(true);
    setError(false);
    try {
      if (preview)
        setAvailable(
          (
            await apiClient.post<{ available: Record<string, number> }>(
              url,
              body,
            )
          ).available,
        );
      else
        setInvites(
          (await apiClient.post<{ invitations: Invitation[] }>(url, body))
            .invitations,
        );
    } catch {
      setError(true);
      setAvailable(undefined);
    } finally {
      setBusy(false);
    }
  }
  function download() {
    const emails = new Map(rows.map((row) => [row.id, row.email]));
    const csv = ["member_id,email,participant_id,url"];
    invites?.forEach((i) => {
      const email = (emails.get(i.member_id) || "")
        .replace(/^[=+@-]/, "'$&")
        .replace(/"/g, '""');
      const url =
        window.location.origin +
        "/survey/" +
        survey +
        "?token=" +
        encodeURIComponent(i.token);
      csv.push(
        [i.member_id, '"' + email + '"', i.participant_id, url].join(","),
      );
    });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob([csv.join("\r\n")], { type: "text/csv;charset=utf-8" }),
    );
    a.download = "panel-" + survey + ".csv";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  }
  return (
    <section className={css.single}>
      {invites ? (
        <>
          <p role="status">
            {invites.length} ·{" "}
            {t(
              "لینک‌ها را اکنون دانلود و خصوصی ارسال کنید. بازیابی ممکن نیست.",
              "Download now and send privately. Links cannot be retrieved later.",
              "Téléchargez et transmettez en privé. Les liens ne seront plus accessibles.",
            )}
          </p>
          <button onClick={download}>
            {t("دانلود لینک‌ها", "Download links", "Télécharger les liens")} CSV
          </button>
          <button
            className={css.ghost}
            onClick={() => {
              setInvites(undefined);
              setAvailable(undefined);
            }}
          >
            {t("ذخیره کردم", "Saved", "Enregistré")}
          </button>
        </>
      ) : !surveys.length ? (
        <p>
          {t(
            "ابتدا پرسشنامه‌ای منتشر کنید.",
            "Publish a survey first.",
            "Publiez d’abord un questionnaire.",
          )}
        </p>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void sample(true);
          }}
        >
          <fieldset disabled={busy || !!available}>
            <label>
              {t("پرسشنامهٔ فعال", "Active survey", "Questionnaire actif")}
              <select
                required
                value={survey}
                onChange={(e) => setSurvey(e.target.value)}
              >
                <option value="">—</option>
                {surveys.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.title} #{s.id}
                  </option>
                ))}
              </select>
            </label>
            <Fields
              caption={t(
                "فیلتر اختیاری پروفایل",
                "Optional profile filter",
                "Filtre de profil facultatif",
              )}
              rows={screen}
              onChange={setScreen}
            />
            <label>
              {t(
                "ویژگی گروه‌بندی (اختیاری)",
                "Grouping attribute (optional)",
                "Attribut de groupe (facultatif)",
              )}
              <input
                maxLength={100}
                value={field}
                onChange={(e) => setField(e.target.value)}
              />
            </label>
            {field.trim() ? (
              <Fields
                numeric
                caption={t("سهمیه‌ها", "Quotas", "Quotas")}
                rows={groups}
                onChange={setGroups}
              />
            ) : (
              <label>
                {t("حجم نمونه", "Sample size", "Taille de l’échantillon")}
                <input
                  type="number"
                  required
                  min={1}
                  max={5000}
                  value={count}
                  onChange={(e) => setCount(e.target.value)}
                />
              </label>
            )}
            {!available && (
              <button>{t("پیش‌نمایش", "Preview", "Aperçu")}</button>
            )}
          </fieldset>
          {available && (
            <>
              <h3>
                {t(
                  "واجد شرایط / درخواستی",
                  "Eligible / requested",
                  "Éligibles / demandés",
                )}
              </h3>
              {Object.entries(quotas).map(([key, n]) => (
                <p key={key}>
                  {key} · {available[key]} / {n}
                </p>
              ))}
              <button
                type="button"
                className={css.ghost}
                disabled={busy}
                onClick={() => setAvailable(undefined)}
              >
                {t("ویرایش", "Edit", "Modifier")}
              </button>
              <button
                type="button"
                disabled={
                  busy ||
                  Object.entries(quotas).some(([k, n]) => !(available[k] >= n))
                }
                onClick={() => void sample(false)}
              >
                {t(
                  "ساخت لینک‌های خصوصی",
                  "Create private links",
                  "Créer des liens privés",
                )}
              </button>
            </>
          )}
          {error && (
            <p role="alert">
              {t(
                "دسترسی، سهمیه‌ها (حداکثر ۵۰۰۰ نفر) و یکتا بودن ویژگی‌ها را بررسی کنید.",
                "Check access, quotas (5000 total maximum) and unique attributes.",
                "Vérifiez les droits, les quotas (5000 au total) et les attributs uniques.",
              )}
            </p>
          )}
        </form>
      )}
    </section>
  );
}
