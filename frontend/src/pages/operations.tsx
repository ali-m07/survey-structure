import { useState, useEffect } from "react";
import { Desk, SurveyChoice, useDesk } from "../components/Desk";
import { useAuth } from "../hooks/useAuth";
import { apiClient, SURVEY_API } from "../services/api";

const base = SURVEY_API + "/operations/cases/";
type Row = {
  id: number;
  subject: string;
  status: string;
  deadline: string;
  overdue: boolean;
};
type Detail = Row & {
  owner_id: number;
  version: number;
  description: string;
  pending: number[];
  tracking: string;
  stage: number;
  stages: { title: string }[];
  attachments: { id: number; name: string }[];
  history: {
    version: number;
    action: string;
    actor_id: number;
    detail: { note?: string };
  }[];
};
export default function Operations() {
  const { tenant } = useAuth();
  return <Inbox key={tenant} />;
}
function Inbox() {
  const { user } = useAuth();
  const [next, setNext] = useState(0);
  const desk = useDesk(),
    { t, run } = desk;
  const [rows, list] = useState<Row[]>([]),
    [item, select] = useState<Detail>(),
    [creating, create] = useState(false);
  const [survey, setSurvey] = useState(""),
    [action, setAction] = useState("note"),
    [assigned, filter] = useState(false);
  const [count, resize] = useState(1);
  const actions: Record<string, string> = {
    note: t("یادداشت", "Note", "Note"),
    approve: t("تأیید", "Approve", "Approuver"),
    reject: t("رد", "Reject", "Refuser"),
    return: t("بازگشت برای اصلاح", "Return", "Renvoyer"),
    resubmit: t("ارسال اصلاحیه", "Resubmit", "Renvoyer après correction"),
    delegate: t("تفویض", "Delegate", "Déléguer"),
    refer: t("ارجاع", "Refer", "Transférer"),
    close: t("بستن", "Close", "Fermer"),
  };
  const states: Record<string, string> = {
    pending: t("در انتظار", "Pending", "En attente"),
    returned: t("نیازمند اصلاح", "Returned", "À corriger"),
    approved: t("تأیید شده", "Approved", "Approuvé"),
    rejected: t("رد شده", "Rejected", "Refusé"),
    closed: t("بسته", "Closed", "Fermé"),
  };
  function refresh(only = assigned, before = 0) {
    return run(async () => {
      const data = await apiClient.get<{ results: Row[] }>(
        base + "?assigned=" + Number(only) + "&before=" + (before || ""),
      );
      setNext(data.results.length === 50 ? data.results[49].id : 0);
      filter(only);
      list(before ? [...rows, ...data.results] : data.results);
    });
  }
  useEffect(() => {
    void refresh();
  }, []);
  function show(x: Detail) {
    select(x);
    create(false);
    setAction("note");
    list(
      assigned && !x.pending.includes(user?.id ?? 0)
        ? rows.filter((r) => r.id !== x.id)
        : [x, ...rows.filter((r) => r.id !== x.id)],
    );
  }
  function open(id: number) {
    void run(async () => show(await apiClient.get<Detail>(base + id + "/")));
  }
  function allowed(a: string) {
    if (!item || !user) return false;
    if (a === "note") return true;
    if (a === "close")
      return (
        user.id === item.owner_id &&
        ["approved", "rejected"].includes(item.status)
      );
    if (a === "resubmit")
      return user.id === item.owner_id && item.status === "returned";
    return item.status === "pending" && item.pending.includes(user.id);
  }
  const url = base + item?.id + "/";
  return (
    <Desk {...desk} title={t("کارتابل پرونده‌ها", "Cases", "Dossiers")}>
      <button
        onClick={() => {
          select(undefined);
          create(true);
        }}
      >
        {t("پرونده جدید", "New case", "Nouveau dossier")}
      </button>
      <button
        onClick={() => {
          create(false);
          select(undefined);
          void refresh(!assigned);
        }}
      >
        {assigned
          ? t("همه", "All", "Tous")
          : t("ارجاع به من", "Assigned to me", "Mes dossiers")}
      </button>
      {creating && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            const stages = Array.from({ length: count }, (_, i) => ({
              title: f.get("title" + i),
              reviewers: String(f.get("users" + i))
                .trim()
                .split(/[,،\s]+/)
                .map(Number),
              quorum: Number(f.get("q" + i)),
            }));
            void run(async () =>
              show(
                await apiClient.post<Detail>(base, {
                  survey_id: Number(survey),
                  subject: f.get("subject"),
                  deadline: new Date(String(f.get("deadline"))).toISOString(),
                  stages,
                  ...(f.get("description")
                    ? { description: f.get("description") }
                    : {}),
                  ...(f.get("submission")
                    ? { submission_id: Number(f.get("submission")) }
                    : {}),
                }),
              ),
            );
          }}
        >
          <SurveyChoice value={survey} change={setSurvey} />
          <label>
            {t("موضوع", "Subject", "Objet")}
            <input required name="subject" maxLength={200} />
          </label>
          <label>
            {t("توضیحات", "Description", "Description")}
            <textarea name="description" maxLength={10000} />
          </label>
          <label>
            {t(
              "شناسه پاسخ (اختیاری)",
              "Submission ID (optional)",
              "Réponse (facultatif)",
            )}
            <input type="number" min="1" name="submission" />
          </label>
          <label>
            {t("مهلت", "Deadline", "Échéance")}
            <input required type="datetime-local" name="deadline" />
          </label>
          {Array.from({ length: count }, (_, i) => (
            <section key={i}>
              <label>
                {t("نام مرحله", "Stage", "Étape")} {i + 1}
                <input required name={"title" + i} maxLength={100} />
              </label>
              <label>
                {t(
                  "شناسه بررسی‌کنندگان با ویرگول",
                  "Reviewer IDs, comma separated",
                  "Identifiants séparés par des virgules",
                )}
                <input
                  required
                  name={"users" + i}
                  placeholder="12, 34"
                  dir="ltr"
                />
              </label>
              <label>
                {t("حداقل رأی", "Quorum", "Quorum")}
                <input
                  required
                  name={"q" + i}
                  type="number"
                  min={1}
                  max={20}
                  defaultValue={1}
                />
              </label>
            </section>
          ))}
          <div>
            <button
              type="button"
              disabled={count === 20}
              onClick={() => resize(count + 1)}
            >
              + {t("مرحله", "Stage", "Étape")}
            </button>
            {count > 1 && (
              <button type="button" onClick={() => resize(count - 1)}>
                −
              </button>
            )}
          </div>
          <button>{t("ثبت پرونده", "Create", "Créer")}</button>
        </form>
      )}
      {item && (
        <section key={item.id + "-" + item.version}>
          <h2>
            {item.subject} · {states[item.status] || item.status}
          </h2>
          <p>{item.description}</p>
          <p>
            {item.stages[item.stage]?.title} · {item.pending.join(", ")}
          </p>
          <label>
            {t("کد پیگیری خصوصی", "Private tracking code", "Code privé")}
            <input readOnly dir="ltr" value={item.tracking} />
          </label>
          {item.history.map((h) => (
            <p key={h.version}>
              #{h.actor_id} · {actions[h.action] || h.action} {h.detail?.note}
            </p>
          ))}
          {item.status !== "closed" && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                void run(async () =>
                  show(
                    await apiClient.post<Detail>(url, {
                      action,
                      version: item.version,
                      ...Object.fromEntries(
                        Array.from(f.entries()).filter(([, v]) => v),
                      ),
                      ...(f.get("expires")
                        ? {
                            expires: new Date(
                              String(f.get("expires")),
                            ).toISOString(),
                          }
                        : {}),
                    }),
                  ),
                );
              }}
            >
              <label>
                {t("اقدام", "Action", "Action")}
                <select
                  value={action}
                  onChange={(e) => setAction(e.target.value)}
                >
                  {Object.entries(actions)
                    .filter(([a]) => allowed(a))
                    .map(([v, l]) => (
                      <option key={v} value={v}>
                        {l}
                      </option>
                    ))}
                </select>
              </label>
              {["refer", "delegate"].includes(action) && (
                <label>
                  {t("شناسه کاربر", "User ID", "Utilisateur")}
                  <input name="user_id" type="number" required min="1" />
                </label>
              )}
              {action === "delegate" && (
                <label>
                  {t("پایان تفویض", "Expires", "Expiration")}
                  <input required type="datetime-local" name="expires" />
                </label>
              )}
              {action === "resubmit" && (
                <label>
                  {t("اصلاحیه", "Revision", "Correction")}
                  <textarea
                    required
                    name="description"
                    defaultValue={item.description}
                  />
                </label>
              )}
              <label>
                {actions.note}
                <textarea
                  name="note"
                  required={["note", "return", "reject"].includes(action)}
                  maxLength={2000}
                />
              </label>
              <button>{t("ثبت اقدام", "Apply", "Appliquer")}</button>
            </form>
          )}
          {item.attachments.map((a) => (
            <button
              key={a.id}
              onClick={() =>
                void run(() =>
                  apiClient.download(url + "attachments/" + a.id + "/", a.name),
                )
              }
            >
              {a.name}
            </button>
          ))}
          {item.status !== "closed" && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                f.set("version", String(item.version));
                void run(async () => {
                  await apiClient.post(url + "attachments/", f);
                  show(await apiClient.get<Detail>(url));
                });
              }}
            >
              <input
                required
                type="file"
                accept=".txt"
                name="file"
                aria-label="TXT"
              />
              <button>
                {t("پیوست متنی", "Attach text", "Joindre")} · TXT ≤ 256 KB
              </button>
            </form>
          )}
          <button
            onClick={() =>
              void run(() =>
                apiClient.download(
                  url + "export/",
                  "case-" + item.id + ".json",
                ),
              )
            }
          >
            {t("خروجی", "Export", "Exporter")} JSON
          </button>
          <button onClick={() => open(item.id)}>
            {t("بارگیری مجدد", "Refresh", "Actualiser")}
          </button>
        </section>
      )}
      <section>
        {!rows.length &&
          !desk.busy &&
          t("پرونده‌ای یافت نشد", "No cases", "Aucun dossier")}
        {rows.map((x) => (
          <div key={x.id}>
            <button onClick={() => open(x.id)}>{x.subject}</button>{" "}
            {states[x.status] || x.status} ·{" "}
            {new Date(x.deadline).toLocaleString()} {x.overdue && "⚠"}
          </div>
        ))}
        {next > 0 && (
          <button onClick={() => void refresh(assigned, next)}>
            {t("بیشتر", "More", "Plus")}
          </button>
        )}
      </section>
    </Desk>
  );
}
