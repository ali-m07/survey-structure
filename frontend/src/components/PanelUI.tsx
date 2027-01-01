import React, { useState } from "react";
import { useLocale } from "../i18n/LocaleProvider";
import css from "./PanelUI.module.css";

export function usePanelText() {
  const { locale } = useLocale();
  return (fa: string, en: string, fr: string) =>
    locale === "fa" ? fa : locale === "fr" ? fr : en;
}

export type Pair = { name: string; value: string };
export const emptyPair = () => ({ name: "", value: "" });

export function dictionary(rows: Pair[], numeric = false) {
  const result: Record<string, string> = Object.create(null);
  for (const item of rows) {
    const name = item.name.trim(),
      value = item.value.trim();
    if (!name && !value && !numeric) continue;
    if (
      !name ||
      !value ||
      name in result ||
      name.length > 100 ||
      value.length > 100
    )
      return null;
    if (numeric && (!Number.isInteger(Number(value)) || Number(value) < 1))
      return null;
    result[name] = value;
  }
  return result;
}

export function Fields({
  caption,
  rows,
  onChange,
  numeric = false,
}: {
  caption: string;
  rows: Pair[];
  numeric?: boolean;
  onChange: (next: Pair[]) => void;
}) {
  const t = usePanelText();
  return (
    <fieldset className={css.attributes}>
      <legend>{caption}</legend>
      {rows.map(({ name, value }, i) => (
        <div key={i} className={css.pair}>
          <label>
            {numeric
              ? t("گروه", "Group", "Groupe")
              : t("ویژگی", "Attribute", "Attribut")}
            <input
              dir="auto"
              required={numeric || !!value}
              maxLength={100}
              value={name}
              onChange={(e) =>
                onChange(
                  rows.map((row, j) =>
                    i === j ? { name: e.target.value, value } : row,
                  ),
                )
              }
            />
          </label>
          <label>
            {numeric
              ? t("تعداد", "Count", "Nombre")
              : t("مقدار", "Value", "Valeur")}
            <input
              dir="auto"
              required={numeric || !!name}
              type={numeric ? "number" : "text"}
              maxLength={100}
              min={1}
              max={5000}
              value={value}
              onChange={(e) =>
                onChange(
                  rows.map((row, j) =>
                    i === j ? { name, value: e.target.value } : row,
                  ),
                )
              }
            />
          </label>
          <button
            type="button"
            className={css.ghost}
            onClick={() =>
              onChange(
                rows.length === 1
                  ? [emptyPair()]
                  : rows.filter((_, j) => i !== j),
              )
            }
            aria-label={
              t("حذف ردیف", "Remove row", "Supprimer la ligne") + " " + (i + 1)
            }
          >
            ×
          </button>
        </div>
      ))}
      <button
        type="button"
        className={css.ghost}
        disabled={rows.length >= (numeric ? 100 : 50)}
        onClick={() => onChange([...rows, emptyPair()])}
      >
        {t("+ افزودن ردیف", "+ Add row", "+ Ajouter une ligne")}
      </button>
    </fieldset>
  );
}

export function Secret({ value, label }: { value: string; label: string }) {
  const t = usePanelText();
  const [copied, setCopied] = useState<boolean>();
  return (
    <div className={css.secret}>
      <label>
        {label}
        <input
          dir="ltr"
          readOnly
          value={value}
          onFocus={(e) => e.target.select()}
        />
      </label>
      <button
        type="button"
        className={css.ghost}
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(value);
            setCopied(true);
          } catch {
            setCopied(false);
          }
        }}
      >
        {copied ? t("کپی شد", "Copied", "Copié") : t("کپی", "Copy", "Copier")}
      </button>
      {copied === false && (
        <p role="alert">
          {t(
            "متن را دستی کپی کنید.",
            "Copy the text manually.",
            "Copiez le texte manuellement.",
          )}
        </p>
      )}
    </div>
  );
}
