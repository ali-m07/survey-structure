import { useTranslation } from "react-i18next";
import { useEffect, useState } from "react";
import { apiClient, SURVEY_API } from "../services/api";
import { DeliveryConsole } from "./DeliveryConsole";

type Hook = {
  id: number;
  url: string;
  enabled: boolean;
  masked_secret: string;
  event_types: string[];
  last_success_at: string | null;
  failure_count: number;
  disabled_at: string | null;
  rotated_at: string | null;
  pending_count: number;
  dead_count: number;
};
const EVENT_TYPES = ["response.completed", "webhook.test"];

export function Webhooks({ surveyId }: { surveyId: number }) {
  const { t } = useTranslation("survey");
  const { t: appT } = useTranslation("app");
  const [hooks, setHooks] = useState<Hook[]>([]);
  const [secret, setSecret] = useState("");
  const [rotated, setRotated] = useState<{ id: number; secret: string } | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const [revision, setRevision] = useState(0);
  const load = async () => {
    try {
      setHooks(await apiClient.get(`${SURVEY_API}/surveys/${surveyId}/webhooks/`));
    } catch (e) {
      setError(String(e));
    }
  };
  useEffect(() => {
    load();
  }, [surveyId]);
  const selectedTypes = (form: HTMLFormElement) =>
    Array.from(form.querySelectorAll<HTMLInputElement>('input[name="event_types"]:checked')).map(
      (input) => input.value,
    );
  return (
    <section className="bg-white p-6 rounded shadow space-y-4">
      <h2 className="text-xl font-bold">{t("hookTitle")}</h2>
      <p>{t("hookIntro")}</p>
      {error && (
        <p role="alert" className="text-red-700">
          {error}
        </p>
      )}
      {secret && (
        <p className="bg-yellow-50 p-3 break-all">
          {t("hookSecret")} <bdi>{secret}</bdi>
        </p>
      )}
      <form
        className="flex flex-wrap gap-3 items-end"
        onSubmit={async (e) => {
          e.preventDefault();
          const form = e.currentTarget;
          try {
            const hook = await apiClient.post<any>(
              `${SURVEY_API}/surveys/${surveyId}/webhooks/`,
              { url: new FormData(form).get("url"), event_types: selectedTypes(form) },
            );
            setSecret(hook.secret);
            setRotated(null);
            load();
          } catch (e) {
            setError(String(e));
          }
        }}
      >
        <label className="grow">
          {t("hookUrl")}
          <input
            name="url"
            type="url"
            required
            placeholder="https://"
            className="border p-2 block w-full"
          />
        </label>
        <fieldset className="flex gap-3 items-center">
          <legend className="text-sm">{appT("webhooks.eventTypes")}</legend>
          {EVENT_TYPES.map((type) => (
            <label key={type} className="flex gap-1 items-center text-sm">
              <input
                type="checkbox"
                name="event_types"
                value={type}
                defaultChecked={type === "response.completed"}
              />
              <bdi>{type}</bdi>
            </label>
          ))}
        </fieldset>
        <button className="border p-2">{t("hookCreate")}</button>
      </form>
      {!hooks.length && <p className="text-gray-600">{t("noHooks")}</p>}
      {hooks.map((hook) => (
        <article key={hook.id} className="border p-3 rounded space-y-3">
          <div className="flex flex-wrap gap-3 justify-between items-start">
            <div className="space-y-1 min-w-0">
              <p className="break-all font-semibold">{hook.url}</p>
              <p className="text-sm text-gray-700">
                {appT("webhooks.maskedSecret")}: <bdi>{hook.masked_secret || "—"}</bdi>
              </p>
              <p className="text-sm text-gray-700">
                {appT("webhooks.eventTypes")}:{" "}
                {hook.event_types?.length ? hook.event_types.join(", ") : appT("webhooks.allEvents")}
              </p>
              <p className="text-sm text-gray-700">
                {appT("webhooks.summary", {
                  pending: hook.pending_count,
                  dead: hook.dead_count,
                  failures: hook.failure_count,
                })}
              </p>
              {hook.rotated_at && (
                <p className="text-sm text-gray-600">{appT("webhooks.rotated")}</p>
              )}
              {hook.disabled_at && (
                <p className="text-sm text-red-700">{appT("webhooks.disabled")}</p>
              )}
            </div>
            <div className="flex flex-wrap gap-3">
              <button
                onClick={async () => {
                  try {
                    await apiClient.post(`${SURVEY_API}/webhooks/${hook.id}/`, {});
                    setRevision((value) => value + 1);
                  } catch (e) {
                    setError(String(e));
                  }
                }}
              >
                {t("hookRetry")}
              </button>
              <button
                onClick={async () => {
                  if (!window.confirm(appT("webhooks.rotateConfirm"))) return;
                  try {
                    const result = await apiClient.post<{ secret: string }>(
                      `${SURVEY_API}/webhooks/${hook.id}/rotate-secret/`,
                      {},
                    );
                    setSecret("");
                    setRotated({ id: hook.id, secret: result.secret });
                    load();
                  } catch (e) {
                    setError(String(e));
                  }
                }}
              >
                {appT("webhooks.rotate")}
              </button>
              <button
                onClick={() => setOpen(open === hook.id ? null : hook.id)}
                aria-expanded={open === hook.id}
              >
                {open === hook.id ? appT("webhooks.hideConsole") : appT("webhooks.showConsole")}
              </button>
              <button
                className="text-red-700"
                onClick={async () => {
                  if (!confirm(t("hookDelete"))) return;
                  try {
                    await apiClient.delete(`${SURVEY_API}/webhooks/${hook.id}/`);
                    load();
                  } catch (e) {
                    setError(String(e));
                  }
                }}
              >
                {t("delete")}
              </button>
            </div>
          </div>
          {rotated?.id === hook.id && (
            <div className="bg-yellow-50 p-3 space-y-2" role="status">
              <p>{appT("webhooks.rotateWarning")}</p>
              <input
                readOnly
                aria-label={appT("webhooks.newSecret")}
                value={rotated.secret}
                className="border p-2 w-full font-mono"
                onFocus={(e) => e.currentTarget.select()}
              />
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => navigator.clipboard?.writeText(rotated.secret)}
                >
                  {appT("webhooks.copy")}
                </button>
                <button type="button" onClick={() => setRotated(null)}>
                  {appT("webhooks.dismiss")}
                </button>
              </div>
            </div>
          )}
          {open === hook.id && <DeliveryConsole webhookId={hook.id} refreshKey={revision} />}
        </article>
      ))}
    </section>
  );
}
