import React, { FormEvent, useState } from "react";
import { Desk, useDesk, SurveyChoice } from "../components/Desk";
import { useAuth } from "../hooks/useAuth";
import { apiClient, SURVEY_API, ApiError } from "../services/api";

const examples = {
  concept: ["A\nB", "P001\nP002"],
  gabor: ["10,20,30", "1,0\n0,1"],
  westendorp: ["", "10,20,30,40\n15,25,35,45"],
  maxdiff: ["A\nB\nC", ""],
  conjoint: [
    '{"attributes":{"Color":["Red","Blue"],"Size":["S","M"]},"tasks":4,"holdout":1,"exclude":[]}',
    "",
  ],
};
type Method = keyof typeof examples;
type StudyResult = {
  method: Method;
  version: string;
  assumptions: string;
  blocks?: string[][];
  tasks?: { profiles: Record<string, string>[]; holdout: boolean }[];
  [key: string]: unknown;
};
const lines = (s: string) =>
  s.trim()
    ? s
        .trim()
        .split(/\r?\n/)
        .map((x) => x.trim())
    : [];
const split = (s: string) => s.split(",").map((x) => x.trim());
function payload(
  method: Method,
  config: string,
  observations: string,
  mode: string,
  size: number,
  version?: string,
) {
  const data = lines(observations);
  if (method === "concept")
    return { design: { concepts: lines(config), mode }, subjects: data };
  if (method === "westendorp")
    return { prices: data.map((x) => split(x).map(Number)) };
  if (method === "gabor")
    return {
      design: { prices: split(config).map(Number) },
      answers: data.map((x) =>
        split(x).map((answer) => {
          if (!["0", "1"].includes(answer)) throw new Error();
          return answer === "1";
        }),
      ),
    };
  const design =
    method === "conjoint" ? JSON.parse(config) : { items: lines(config), size };
  if (!data.length) return { design };
  if (!version) throw new Error();
  const answers = data.map((x) => {
    const values = split(x);
    if (
      values.length !== (method === "maxdiff" ? 3 : 2) ||
      values.some((v) => !v)
    )
      throw new Error();
    return method === "maxdiff"
      ? { block: Number(values[0]), best: values[1], worst: values[2] }
      : { task: Number(values[0]), choice: Number(values[1]) };
  });
  return { design, answers, version };
}

export default function Studies() {
  const { tenant, authenticated, loading } = useAuth();
  return authenticated && !loading ? <Lab key={tenant} /> : null;
}

function Lab() {
  const { t, busy, run, error } = useDesk();
  const [survey, setSurvey] = useState("");
  const [method, setMethod] = useState<Method>("concept");
  const [config, setConfig] = useState(examples.concept[0]);
  const [data, setData] = useState(examples.concept[1]);
  const [mode, setMode] = useState("single");
  const [size, setSize] = useState(2);
  const [result, setResult] = useState<StudyResult>();
  const [warning, setWarning] = useState("");
  const versioned = method === "conjoint" || method === "maxdiff";
  const names = {
    concept: t("آزمون مفهوم", "Concept test", "Test de concept"),
    gabor: "Gabor–Granger",
    westendorp: "Van Westendorp",
    maxdiff: "MaxDiff",
    conjoint: t("تحلیل توأمان", "Conjoint", "Analyse conjointe"),
  };
  const configLabel = {
    concept: t(
      "هر مفهوم در یک خط",
      "One concept per line",
      "Un concept par ligne",
    ),
    gabor: t(
      "قیمت‌های صعودی با ویرگول",
      "Ascending prices, comma-separated",
      "Prix croissants séparés par des virgules",
    ),
    westendorp: "",
    maxdiff: t(
      "هر گزینه در یک خط",
      "One item per line",
      "Un élément par ligne",
    ),
    conjoint: t(
      "ویژگی‌ها و طرح (JSON)",
      "Attributes and design (JSON)",
      "Attributs et plan (JSON)",
    ),
  };
  const dataLabel = {
    concept: t(
      "هر شناسهٔ ناشناس در یک خط",
      "One anonymous ID per line",
      "Un identifiant anonyme par ligne",
    ),
    gabor: t(
      "هر فرد یک خط، بله ۱ و خیر ۰ با ویرگول انگلیسی",
      "One respondent per line, 1 for yes and 0 for no, comma-separated",
      "Une personne par ligne, 1 pour oui et 0 pour non, séparés par des virgules",
    ),
    westendorp: t(
      "خیلی ارزان، ارزان، گران، خیلی گران (هر فرد یک خط با ویرگول انگلیسی)",
      "Too cheap, cheap, expensive, too expensive (one line each)",
      "Trop bas, bas, élevé, trop élevé (une ligne par personne)",
    ),
    maxdiff: t(
      "هر خط شمارهٔ بلوک از صفر، بهترین، بدترین با ویرگول انگلیسی",
      "One line per choice (block index from 0, best, worst)",
      "Une ligne par choix (indice du bloc à partir de 0, meilleur, pire)",
    ),
    conjoint: t(
      "شمارهٔ تمرین از صفر، انتخاب 0 یا 1 با ویرگول انگلیسی",
      "One line per choice (task index from 0, choice 0 or 1)",
      "Une ligne par choix (indice de tâche à partir de 0, choix 0 ou 1)",
    ),
  };
  function reset() {
    setResult(undefined);
    setWarning("");
    if (versioned) setData("");
  }
  function submit(e: FormEvent) {
    e.preventDefault();
    setWarning("");
    void run(async () => {
      try {
        const body = payload(method, config, data, mode, size, result?.version);
        const output = await apiClient.post<StudyResult>(
          SURVEY_API + "/studies/" + survey + "/" + method + "/",
          body,
        );
        setResult(output);
      } catch (err) {
        if (err instanceof ApiError && err.status === 404)
          setWarning(
            t(
              "روش فعال نیست یا پرسشنامه در دسترس نیست.",
              "Method disabled or survey unavailable.",
              "Méthode désactivée ou questionnaire indisponible.",
            ),
          );
        else if (err instanceof ApiError && err.status !== 400) throw err;
        else
          setWarning(
            t(
              "قالب داده‌ها و مقادیر را بررسی کنید.",
              "Check input format and values.",
              "Vérifiez le format et les valeurs.",
            ),
          );
      }
    });
  }
  function download(output: StudyResult) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob([JSON.stringify(output, null, 2)], { type: "application/json" }),
    );
    a.download = method + "-" + survey + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  }
  return (
    <Desk
      title={t("آزمایشگاه مطالعات", "Study lab", "Laboratoire d’études")}
      busy={busy}
      error={warning || error}
    >
      <p>
        {t(
          "داده‌ها نمونه‌اند. فقط از شناسهٔ ناشناس استفاده کنید. هر روش تا تأیید متخصص غیرفعال است و نتایج ذخیره نمی‌شوند.",
          "Example data. Use anonymous IDs only. Methods are disabled until specialist validation. Results are not saved.",
          "Données exemples. Identifiants anonymes uniquement. Méthodes désactivées avant validation spécialisée. Résultats non enregistrés.",
        )}
      </p>
      <form onSubmit={submit}>
        <SurveyChoice
          value={survey}
          change={(id) => {
            setSurvey(id);
            reset();
          }}
        />
        <label>
          {t("روش", "Method", "Méthode")}
          <select
            value={method}
            onChange={(e) => {
              const next = e.target.value as Method;
              reset();
              setMethod(next);
              setConfig(examples[next][0]);
              setData(examples[next][1]);
              setSize(2);
            }}
          >
            {Object.entries(names).map(([key, label]) => (
              <option value={key} key={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
        {method === "concept" && (
          <label>
            {t("نحوهٔ نمایش", "Presentation", "Présentation")}
            <select
              value={mode}
              onChange={(e) => {
                reset();
                setMode(e.target.value);
              }}
            >
              <option value="single">{t("تکی", "Single", "Unique")}</option>
              <option value="sequential">
                {t("پیاپی", "Sequential", "Séquentielle")}
              </option>
            </select>
          </label>
        )}
        {method !== "westendorp" && (
          <label>
            {configLabel[method]}
            <textarea
              dir="auto"
              required
              rows={4}
              value={config}
              onChange={(e) => {
                reset();
                setConfig(e.target.value);
              }}
            />
          </label>
        )}
        {method === "maxdiff" && (
          <label>
            {t("تعداد گزینه در بلوک", "Block size", "Taille du bloc")}
            <input
              required
              type="number"
              min={2}
              max={8}
              value={size || ""}
              onChange={(e) => {
                reset();
                setSize(Number(e.target.value));
              }}
            />
          </label>
        )}
        {versioned && result && (
          <section>
            <h2>{t("طرح تولیدشده", "Generated design", "Plan généré")}</h2>
            <bdi>{result.version}</bdi>
            {(result.blocks || result.tasks || []).map((item, i) => (
              <div key={i} dir="ltr">
                #{i} ·{" "}
                {Array.isArray(item)
                  ? item.join(" / ")
                  : item.profiles
                      .map((p, n) => n + " " + JSON.stringify(p))
                      .join(" / ")}
              </div>
            ))}
            <button
              type="button"
              onClick={() => {
                reset();
              }}
            >
              {t(
                "پاک کردن انتخاب‌ها و طرح",
                "Clear choices and design",
                "Effacer les choix et le plan",
              )}
            </button>
          </section>
        )}
        {(!versioned || result) && (
          <label>
            {dataLabel[method]}
            <textarea
              dir="ltr"
              rows={5}
              value={data}
              required
              onChange={(e) => {
                setData(e.target.value);
                setWarning("");
                if (!versioned) setResult(undefined);
                else if (result)
                  setResult({
                    method,
                    version: result.version,
                    assumptions: result.assumptions,
                    blocks: result.blocks,
                    tasks: result.tasks,
                  });
              }}
            />
          </label>
        )}
        <button>
          {versioned && !result
            ? t("تولید طرح", "Generate design", "Générer le plan")
            : t("اجرا", "Run", "Exécuter")}
        </button>
      </form>
      {result && (
        <section>
          <h2>{t("نتیجه", "Result", "Résultat")}</h2>
          <p dir="auto">{result.assumptions}</p>
          {Object.entries(result)
            .filter(
              ([key, value]) =>
                value !== undefined &&
                !["method", "assumptions", "blocks", "tasks"].includes(key),
            )
            .map(([key, value]) => (
              <details
                key={key}
                open={key !== "version" && key !== "pair_exposures"}
              >
                <summary>{key}</summary>
                <pre>{JSON.stringify(value, null, 2)}</pre>
              </details>
            ))}
          <button onClick={() => download(result)}>
            {t("دانلود", "Download", "Télécharger")} JSON
          </button>
        </section>
      )}
    </Desk>
  );
}
