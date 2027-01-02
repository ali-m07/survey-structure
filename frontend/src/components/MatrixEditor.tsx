import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocale } from "../i18n/LocaleProvider";
import { spreadsheetOptions } from "../lib/csvImport";
import { likertPresets } from "../lib/likertPresets";
import type { Rules, SurveyLocale } from "../types/survey";
import styles from "../styles/Builder.module.css";

type Axis = "rows" | "columns";
type Item = { id: string; text: string };

export function validAxis(values: string[]) {
  return values.length > 0 && values.every(value => value.trim()) &&
    new Set(values.map(value => value.trim())).size === values.length;
}

export default function MatrixEditor({ rules, columns, change, save, language }: {
  rules: Rules;
  columns: string[];
  change: (key: Axis, values: string[]) => void;
  save: () => void;
  language: SurveyLocale;
}) {
  const { t } = useTranslation("survey");
  const { locale } = useLocale();
  const text = (fa: string, en: string, fr: string) => ({ fa, en, fr })[locale];
  const presets = likertPresets.map(preset => ({
    ...preset, labels: preset.keys.map(key => t("studio." + key, { lng: language })),
  }));
  const current = presets.find(preset =>
    preset.labels.length === columns.length && preset.labels.every((item, index) => item === columns[index])
  );
  return (
    <div className={styles.matrixEditor}>
      <p>{text("برای هر سطر یک عبارت بنویسید. همهٔ سطرها از گزینه‌های یکسان استفاده می‌کنند.",
        "Enter one statement per row. All rows share the same choices.",
        "Saisissez un énoncé par ligne. Les choix sont communs à toutes les lignes.")}</p>
      <AxisList axis="rows" values={rules.rows || []} change={change} save={save} />
      <label className={styles.matrixPreset}>
        {t("studio.likertPresets")}
        <select value={current?.id || "custom"} onChange={event => {
          const preset = presets.find(item => item.id === event.target.value);
          if (!preset) return;
          change("columns", preset.labels);
          save();
        }}>
          {presets.map(item => <option key={item.id} value={item.id}>{t("studio." + item.label)}</option>)}
          <option value="custom" disabled>{text("سفارشی", "Custom", "Personnalisé")}</option>
        </select>
      </label>
      <AxisList axis="columns" values={columns} change={change} save={save} />
    </div>
  );
}

function AxisList({ axis, values, change, save }: {
  axis: Axis;
  values: string[];
  change: (key: Axis, values: string[]) => void;
  save: () => void;
}) {
  const { t } = useTranslation("survey");
  const { t: extra } = useTranslation("builderExtras");
  const { locale } = useLocale();
  const text = (fa: string, en: string, fr: string) => ({ fa, en, fr })[locale];
  const rows = axis === "rows";
  const title = rows ? text("سطرها · عبارت‌ها", "Rows · Statements", "Lignes · Énoncés")
    : text("ستون‌ها · گزینه‌ها", "Columns · Choices", "Colonnes · Choix");
  const addLabel = rows ? text("افزودن سطر", "Add row", "Ajouter une ligne")
    : text("افزودن ستون", "Add column", "Ajouter une colonne");
  const [items, setItems] = useState<Item[]>(() => values.map((value, index) => ({ id: String(index), text: value })));
  const [paste, setPaste] = useState("");
  const [error, setError] = useState("");
  const [marker, setMarker] = useState<{ index: number; after: boolean }>();
  const dragged = useRef<string>();
  const focus = useRef<string>();
  const inputs = useRef(new Map<string, HTMLInputElement>());
  useEffect(() => {
    setItems(previous => {
      if (previous.length === values.length && previous.every((item, i) => item.text === values[i])) return previous;
      const ids = new Map(previous.map(item => [item.text, item.id]));
      return values.map(value => ({ id: ids.get(value) || crypto.randomUUID(), text: value }));
    });
  }, [values]);
  useEffect(() => {
    if (focus.current) {
      inputs.current.get(focus.current)?.focus();
      focus.current = undefined;
    }
  }, [items]);

  function apply(next: Item[], immediately = false) {
    setItems(next);
    const labels = next.map(item => item.text);
    setError("");
    change(axis, labels);
    if (immediately && validAxis(labels)) save();
  }

  function add(index: number) {
    const id = crypto.randomUUID();
    focus.current = id;
    const next = [...items];
    next.splice(index, 0, { id, text: "" });
    apply(next);
  }

  function move(from: number, to: number) {
    if (from < 0 || to < 0 || to >= items.length || from === to) return;
    const next = [...items];
    next.splice(to, 0, ...next.splice(from, 1));
    apply(next, true);
  }

  function importRows(raw: string, start: number, count: number) {
    const labels = spreadsheetOptions(raw);
    if (!labels.length) {
      setError(extra("badLabels"));
      return;
    }
    const next = [...items];
    next.splice(start, count, ...labels.map(value => ({ id: crypto.randomUUID(), text: value })));
    if (!validAxis(next.map(item => item.text))) {
      setError(extra("badLabels"));
      return;
    }
    apply(next, true);
    setPaste("");
  }

  const clearDrag = () => {
    dragged.current = undefined;
    setMarker(undefined);
  };
  return (
    <section className={styles.matrixAxis} data-axis={axis} aria-label={title}>
      <h3>{title} <span>{items.length.toLocaleString(locale)}</span></h3>
      <details>
        <summary>{text("چسباندن از اکسل", "Paste from Excel", "Coller depuis Excel")}</summary>
        <label>{text("هر سطر یک مورد", "One item per row", "Un élément par ligne")}
          <textarea rows={3} dir="auto" value={paste} onChange={event => setPaste(event.target.value)} />
        </label>
        <div className={styles.matrixActions}>
          <button type="button" disabled={!paste.trim()} onClick={() => importRows(paste, 0, items.length)}>
            {text("جایگزینی فهرست", "Replace list", "Remplacer la liste")}
          </button>
          <button type="button" disabled={!paste.trim()} onClick={() => importRows(paste, items.length, 0)}>
            {text("افزودن به انتها", "Append", "Ajouter à la fin")}
          </button>
        </div>
      </details>
      {(error || !validAxis(items.map(item => item.text))) && <p role="alert" className={styles.optionError}>
        {error || extra("badLabels")}
      </p>}
      {items.map((item, index) => {
        const name = rows ? t("studio.rowNumber", { number: index + 1 }) : t("studio.optionNumber", { number: index + 1 });
        return (
          <div key={item.id}
            className={styles.optionRow + (marker?.index === index ? " " + (marker.after ? styles.optionAfter : styles.optionBefore) : "")}
            onDragOver={event => {
              if (!dragged.current) return;
              event.preventDefault();
              event.stopPropagation();
              const box = event.currentTarget.getBoundingClientRect();
              setMarker({ index, after: event.clientY > box.top + box.height / 2 });
            }}
            onDragLeave={event => {
              if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setMarker(undefined);
            }}
            onDrop={event => {
              if (!dragged.current) return;
              event.preventDefault();
              event.stopPropagation();
              const from = items.findIndex(entry => entry.id === dragged.current);
              const box = event.currentTarget.getBoundingClientRect();
              const after = event.clientY > box.top + box.height / 2;
              clearDrag();
              move(from, index + Number(after) - Number(from < index));
            }}>
            <span className={styles.optionGrip} title={t("studio.dragHandle")} aria-hidden="true" draggable
              onDragStart={event => {
                event.stopPropagation();
                dragged.current = item.id;
                event.dataTransfer.effectAllowed = "move";
                event.dataTransfer.setData("text/plain", item.id);
              }} onDragEnd={clearDrag}>⋮⋮</span>
            <label>{name}
              <input dir="auto" value={item.text} enterKeyHint="next"
                ref={node => { if (node) inputs.current.set(item.id, node); else inputs.current.delete(item.id); }}
                onChange={event => apply(items.map(entry => entry.id === item.id ? { ...entry, text: event.target.value } : entry))}
                onBlur={() => {
                  if (!item.text.trim() && items.length > 1) apply(items.filter(entry => entry.id !== item.id), true);
                  else if (validAxis(items.map(entry => entry.text))) save();
                }}
                onKeyDown={event => {
                  if (event.key === "Enter" && !event.nativeEvent.isComposing && !event.repeat) {
                    event.preventDefault();
                    if (item.text.trim()) add(index + 1);
                  }
                }}
                onPaste={event => {
                  const input = event.clipboardData.getData("text/plain");
                  if (!/[\r\n\t]/.test(input)) return;
                  event.preventDefault();
                  const replace = !item.text.trim() ||
                    (event.currentTarget.selectionStart === 0 && event.currentTarget.selectionEnd === item.text.length);
                  importRows(input, replace ? index : index + 1, replace ? 1 : 0);
                }} />
            </label>
            <button type="button" disabled={!index} aria-label={t("moveUp") + " · " + name}
              onClick={() => move(index, index - 1)}>↑</button>
            <button type="button" disabled={index === items.length - 1} aria-label={t("moveDown") + " · " + name}
              onClick={() => move(index, index + 1)}>↓</button>
            <button type="button" disabled={items.length <= 1} aria-label={t("delete") + " · " + name}
              onClick={() => apply(items.filter(entry => entry.id !== item.id), true)}>×</button>
          </div>
        );
      })}
      <button type="button" onClick={() => add(items.length)}>+ {addLabel}</button>
    </section>
  );
}
