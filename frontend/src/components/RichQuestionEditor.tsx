import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { useTranslation } from "react-i18next";
import { useLocale } from "../i18n/LocaleProvider";
import QuestionContent, { sanitizeQuestionHtml } from "./QuestionContent";
import type { Question } from "../types/survey";
import { savePendingFields } from "../services/autosave";
import {
  escapePlainText,
  normalizeLinkUrl,
  strippedConstructs,
  type StrippedCode,
} from "../lib/richText";
import styles from "./RichQuestionEditor.module.css";

type Props = {
  question: Question;
  save: (html: string) => Promise<void>;
  pipingQuestions?: { id: number; label: string }[];
};

type Tab = "visual" | "html";

const MAX_HTML = 50000;
const SAVE_DELAY = 900;

const STRIPPED_LABEL: Record<StrippedCode, string> = {
  script: "richStripped_script",
  handler: "richStripped_handler",
  javascriptUrl: "richStripped_javascriptUrl",
  iframe: "richStripped_iframe",
  object: "richStripped_object",
  embed: "richStripped_embed",
  img: "richStripped_img",
  unsupportedTag: "richStripped_unsupportedTag",
};

function seedHtml(question: Question): string {
  const html = question.question_html ?? "";
  if (html.trim()) return html;
  if (!question.question_text.trim()) return "";
  return `<p>${escapePlainText(question.question_text)}</p>`;
}

/** Insert plain text at the caret; execCommand with a DOM fallback. */
function insertPlainText(text: string) {
  if (exec("insertText", text)) return;
  const selection = window.getSelection();
  if (!selection || !selection.rangeCount) return;
  const range = selection.getRangeAt(0);
  range.deleteContents();
  range.insertNode(document.createTextNode(text));
  range.collapse(false);
  selection.removeAllRanges();
  selection.addRange(range);
}

/** Apply a style property to the current selection without execCommand. */
function applyStyleToSelection(range: Range | null, property: string, value: string) {
  if (typeof document === "undefined") return;
  const selection = window.getSelection();
  if (!selection) return;
  if (range) {
    selection.removeAllRanges();
    selection.addRange(range);
  }
  if (!selection.rangeCount) return;
  const active = selection.getRangeAt(0);
  if (active.collapsed) return;
  const fragment = active.extractContents();
  const span = document.createElement("span");
  span.style.setProperty(property, value);
  span.appendChild(fragment);
  active.insertNode(span);
  selection.removeAllRanges();
  const next = document.createRange();
  next.selectNodeContents(span);
  selection.addRange(next);
}

function exec(command: string, value?: string) {
  try {
    return document.execCommand(command, false, value);
  } catch {
    return false;
  }
}

/** Wrap the current selection in an element (fallback for code/pre). */
function wrapSelection(tag: string) {
  if (typeof document === "undefined") return;
  const selection = window.getSelection();
  if (!selection || !selection.rangeCount) return;
  const range = selection.getRangeAt(0);
  if (range.collapsed) return;
  const wrapper = document.createElement(tag);
  wrapper.appendChild(range.extractContents());
  range.insertNode(wrapper);
  selection.removeAllRanges();
  const next = document.createRange();
  next.selectNodeContents(wrapper);
  selection.addRange(next);
}

export default function RichQuestionEditor({
  question,
  save,
  pipingQuestions = [],
}: Props) {
  const { t } = useTranslation("builderExtras");
  const { direction } = useLocale();
  const [tab, setTab] = useState<Tab>("visual");
  const [draft, setDraft] = useState<string>(() => seedHtml(question));
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "unsaved" | "error">("idle");
  const [error, setError] = useState("");
  const [pipingId, setPipingId] = useState("");
  const [tableActive, setTableActive] = useState(false);

  const surfaceRef = useRef<HTMLDivElement | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const pending = useRef<string | null>(null);
  const sequence = useRef(Promise.resolve());
  const saver = useRef(save);
  saver.current = save;
  const external = useRef<string>(question.question_html ?? "");
  const lastQuestion = useRef(question.id);

  const sanitized = useMemo(() => {
    if (typeof document === "undefined") return draft;
    try {
      return sanitizeQuestionHtml(draft);
    } catch {
      return draft;
    }
  }, [draft]);

  const stripped = useMemo(() => strippedConstructs(draft), [draft]);
  const tooLong = draft.length > MAX_HTML;

  const flush = useCallback(() => {
    if (timer.current) clearTimeout(timer.current);
    const next = pending.current;
    if (next === null) return sequence.current;
    pending.current = null;
    setStatus("saving");
    setError("");
    sequence.current = sequence.current
      .catch(() => {})
      .then(() => saver.current(next))
      .then(() => setStatus(pending.current === null ? "saved" : "unsaved"))
      .catch((e) => {
        if (pending.current === null) pending.current = next;
        setStatus("error");
        setError(String(e instanceof Error ? e.message : e));
        throw e;
      });
    sequence.current.catch(() => {});
    return sequence.current;
  }, []);

  const schedule = useCallback(
    (value: string) => {
      pending.current = value;
      setStatus("unsaved");
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => {
        flush().catch(() => {});
      }, SAVE_DELAY);
    },
    [flush],
  );

  // Reset when a different question is selected.
  useEffect(() => {
    if (lastQuestion.current === question.id) return;
    lastQuestion.current = question.id;
    if (timer.current) clearTimeout(timer.current);
    pending.current = null;
    external.current = question.question_html ?? "";
    setDraft(seedHtml(question));
    setStatus("idle");
    setError("");
  }, [question.id, question.question_html, question.question_text]);

  // Adopt externally changed HTML (e.g. a revision reload) without clobbering typing.
  useEffect(() => {
    const incoming = question.question_html ?? "";
    if (incoming === external.current) return;
    external.current = incoming;
    if (pending.current !== null) return;
    setDraft(incoming);
  }, [question.question_html]);

  // Flush pending save on unmount and warn on unload.
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (pending.current !== null) {
        event.preventDefault();
        event.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", warn);
    return () => {
      window.removeEventListener("beforeunload", warn);
      flush().catch(() => {});
    };
  }, [flush]);

  // Keep the contentEditable in sync with the draft only when switching tabs
  // or adopting an external value; never on every keystroke.
  useEffect(() => {
    const surface = surfaceRef.current;
    if (!surface || tab !== "visual") return;
    if (surface.innerHTML === sanitized) return;
    try {
      if (sanitizeQuestionHtml(surface.innerHTML) === sanitized) return;
    } catch {
      // Fall through and resync.
    }
    const selection = window.getSelection();
    const hadFocus = document.activeElement === surface;
    surface.innerHTML = sanitized;
    if (hadFocus && selection) {
      const range = document.createRange();
      range.selectNodeContents(surface);
      range.collapse(false);
      selection.removeAllRanges();
      selection.addRange(range);
    }
  }, [tab, sanitized, question.id]);

  const commitVisual = useCallback(() => {
    const surface = surfaceRef.current;
    if (!surface) return;
    const html = sanitizeQuestionHtml(surface.innerHTML);
    setDraft(html);
    schedule(html);
  }, [schedule]);

  // While typing in the visual editor, sanitize on a short debounce so the
  // draft (and therefore the preview) stays clean without touching the DOM
  // mid-keystroke.
  const sanitizeTimer = useRef<ReturnType<typeof setTimeout>>();
  useEffect(
    () => () => {
      if (sanitizeTimer.current) clearTimeout(sanitizeTimer.current);
    },
    [],
  );

  const switchTab = async (next: Tab) => {
    if (next === tab) return;
    if (sanitizeTimer.current) clearTimeout(sanitizeTimer.current);
    const current = tab === "visual" ? sanitizeQuestionHtml(surfaceRef.current?.innerHTML ?? draft) : draft;
    setDraft(current);
    pending.current = current;
    try {
      await savePendingFields();
      await flush();
    } catch {
      // Errors already surfaced in state.
    }
    setTab(next);
  };

  const onTabKeyDown = (event: ReactKeyboardEvent<HTMLButtonElement>) => {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
    event.preventDefault();
    const next: Tab = tab === "visual" ? "html" : "visual";
    void switchTab(next);
    document.getElementById(`rich-tab-${question.id}-${next}`)?.focus();
  };

  const runCommand = (command: string, value?: string) => {
    surfaceRef.current?.focus();
    const ok = exec(command, value);
    if (!ok) {
      // Manual fallbacks where execCommand is unsupported.
      if (command === "formatBlock" && value === "code") wrapSelection("code");
      if (command === "formatBlock" && value === "pre") wrapSelection("pre");
    }
    commitVisual();
  };

  const applyColor = (property: "color" | "background-color", value: string) => {
    const surface = surfaceRef.current;
    if (!surface) return;
    surface.focus();
    const selection = window.getSelection();
    const saved =
      selection && selection.rangeCount && surface.contains(selection.getRangeAt(0).commonAncestorContainer)
        ? selection.getRangeAt(0).cloneRange()
        : null;
    const ok = exec(property === "color" ? "foreColor" : "hiliteColor", value);
    if (!ok || !saved) applyStyleToSelection(saved, property, value);
    else if (saved && !saved.collapsed) {
      // execCommand may return true while ignoring hiliteColor; ensure the style.
      const current = window.getSelection()?.getRangeAt(0);
      if (!current || current.collapsed) applyStyleToSelection(saved, property, value);
    }
    commitVisual();
  };

  const insertLink = () => {
    const raw = window.prompt(t("richLinkPrompt"), "https://");
    if (raw === null) return;
    const url = normalizeLinkUrl(raw);
    if (!url) {
      setError(t("richLinkInvalid"));
      return;
    }
    setError("");
    surfaceRef.current?.focus();
    exec("createLink", url);
    surfaceRef.current?.querySelectorAll("a[href]").forEach((link) => {
      link.setAttribute("rel", "noopener noreferrer");
    });
    commitVisual();
  };

  const insertTable = () => {
    const html =
      '<table><thead><tr><th scope="col">A</th><th scope="col">B</th></tr></thead>' +
      "<tbody><tr><td></td><td></td></tr></tbody></table><p><br></p>";
    surfaceRef.current?.focus();
    exec("insertHTML", html);
    setTableActive(true);
    commitVisual();
  };

  const addTableRow = () => {
    const surface = surfaceRef.current;
    if (!surface) return;
    const selection = window.getSelection();
    let cell: HTMLElement | null = null;
    if (selection && selection.anchorNode) {
      let node: Node | null = selection.anchorNode;
      while (node && node !== surface) {
        if (node.nodeType === 1 && /^(TD|TH)$/.test((node as Element).tagName)) {
          cell = node as HTMLElement;
          break;
        }
        node = node.parentNode;
      }
    }
    const table = cell?.closest("table") ?? surface.querySelector("table");
    if (!table) return;
    const row = cell?.closest("tr") ?? table.querySelector("tbody tr, tr");
    const columns = row ? row.children.length : 2;
    const next = document.createElement("tr");
    for (let i = 0; i < columns; i += 1) {
      const td = document.createElement("td");
      td.innerHTML = "<br>";
      next.appendChild(td);
    }
    const tbody = table.querySelector("tbody") ?? table;
    tbody.appendChild(next);
    setTableActive(true);
    commitVisual();
  };

  const addTableColumn = () => {
    const surface = surfaceRef.current;
    if (!surface) return;
    const table = surface.querySelector("table");
    if (!table) return;
    table.querySelectorAll("tr").forEach((row) => {
      const last = row.lastElementChild;
      const cell = document.createElement(last && last.tagName === "TH" ? "th" : "td");
      if (cell.tagName === "TH") cell.setAttribute("scope", "col");
      cell.innerHTML = "<br>";
      row.appendChild(cell);
    });
    setTableActive(true);
    commitVisual();
  };

  const insertPiping = () => {
    const id = Number(pipingId);
    if (!id) return;
    const surface = surfaceRef.current;
    if (!surface) return;
    surface.focus();
    insertPlainText(`{{${id}}}`);
    setPipingId("");
    commitVisual();
  };

  const onVisualInput = () => {
    const surface = surfaceRef.current;
    if (!surface) return;
    setTableActive(!!surface.querySelector("table"));
    // Keep the caret: update the draft on a short debounce and only resync the
    // DOM (in the effect above) when the sanitized output actually differs.
    if (sanitizeTimer.current) clearTimeout(sanitizeTimer.current);
    sanitizeTimer.current = setTimeout(() => {
      const latest = surfaceRef.current;
      if (!latest) return;
      const next = sanitizeQuestionHtml(latest.innerHTML);
      setDraft(next);
      schedule(next);
    }, 120);
  };

  const applyNow = () => {
    const html = tab === "visual" ? sanitizeQuestionHtml(surfaceRef.current?.innerHTML ?? draft) : draft;
    setDraft(html);
    pending.current = html;
    flush().catch(() => {});
  };

  const applyDisabled = tooLong || status === "saving";

  const strippedLabels = stripped.map((code) => t(STRIPPED_LABEL[code]));

  // Toolbar buttons keep the contentEditable selection: prevent focus theft on
  // mouse down (but let selects/color inputs receive focus normally).
  const keepSelection = (event: React.MouseEvent) => {
    const target = event.target as HTMLElement;
    if (target.closest("select, input, label")) return;
    event.preventDefault();
  };

  return (
    <div dir={direction}>
      <div className={styles.editor}>
        <div className={styles.workspace}>
          <div role="tablist" aria-label={t("richToolbar")} className={styles.tabs}>
            <button
              type="button"
              role="tab"
              id={`rich-tab-${question.id}-visual`}
              aria-selected={tab === "visual"}
              aria-controls={`rich-panel-${question.id}-visual`}
              tabIndex={tab === "visual" ? 0 : -1}
              onClick={() => void switchTab("visual")}
              onKeyDown={onTabKeyDown}
            >
              {t("richTabVisual")}
            </button>
            <button
              type="button"
              role="tab"
              id={`rich-tab-${question.id}-html`}
              aria-selected={tab === "html"}
              aria-controls={`rich-panel-${question.id}-html`}
              tabIndex={tab === "html" ? 0 : -1}
              onClick={() => void switchTab("html")}
              onKeyDown={onTabKeyDown}
            >
              {t("richTabHtml")}
            </button>
          </div>

          {tab === "visual" && (
            <div
              role="tabpanel"
              id={`rich-panel-${question.id}-visual`}
              aria-labelledby={`rich-tab-${question.id}-visual`}
            >
              <div
                className={styles.toolbar}
                role="toolbar"
                aria-label={t("richToolbar")}
                onMouseDown={keepSelection}
              >
                <span className={styles.group}>
                  <button type="button" title={t("richBold")} aria-label={t("richBold")} onClick={() => runCommand("bold")}>
                    <b>B</b>
                  </button>
                  <button type="button" title={t("richItalic")} aria-label={t("richItalic")} onClick={() => runCommand("italic")}>
                    <i>I</i>
                  </button>
                  <button type="button" title={t("richUnderline")} aria-label={t("richUnderline")} onClick={() => runCommand("underline")}>
                    <u>U</u>
                  </button>
                  <button type="button" title={t("richStrike")} aria-label={t("richStrike")} onClick={() => runCommand("strikeThrough")}>
                    <s>S</s>
                  </button>
                </span>
                <span className={styles.group}>
                  <button type="button" title={t("richHeading2")} aria-label={t("richHeading2")} onClick={() => runCommand("formatBlock", "h2")}>
                    H2
                  </button>
                  <button type="button" title={t("richHeading3")} aria-label={t("richHeading3")} onClick={() => runCommand("formatBlock", "h3")}>
                    H3
                  </button>
                  <button type="button" title={t("richParagraph")} aria-label={t("richParagraph")} onClick={() => runCommand("formatBlock", "p")}>
                    ¶
                  </button>
                </span>
                <span className={styles.group}>
                  <button type="button" title={t("richBullets")} aria-label={t("richBullets")} onClick={() => runCommand("insertUnorderedList")}>
                    •
                  </button>
                  <button type="button" title={t("richNumbered")} aria-label={t("richNumbered")} onClick={() => runCommand("insertOrderedList")}>
                    1.
                  </button>
                  <button type="button" title={t("richQuote")} aria-label={t("richQuote")} onClick={() => runCommand("formatBlock", "blockquote")}>
                    ❝
                  </button>
                </span>
                <span className={styles.group}>
                  <button type="button" title={t("richLink")} aria-label={t("richLink")} onClick={insertLink}>
                    🔗
                  </button>
                  <button type="button" title={t("richTable")} aria-label={t("richTable")} onClick={insertTable}>
                    ▦
                  </button>
                  <button type="button" title={t("richAddRow")} aria-label={t("richAddRow")} disabled={!tableActive} onClick={addTableRow}>
                    +↧
                  </button>
                  <button type="button" title={t("richAddColumn")} aria-label={t("richAddColumn")} disabled={!tableActive} onClick={addTableColumn}>
                    +→
                  </button>
                </span>
                <span className={styles.group}>
                  <label className={styles.colorButton} title={t("richTextColor")}>
                    <span aria-hidden="true">A</span>
                    <input
                      type="color"
                      aria-label={t("richTextColor")}
                      onChange={(e) => applyColor("color", e.target.value)}
                    />
                  </label>
                  <label className={styles.colorButton} title={t("richBgColor")}>
                    <span aria-hidden="true">▧</span>
                    <input
                      type="color"
                      aria-label={t("richBgColor")}
                      onChange={(e) => applyColor("background-color", e.target.value)}
                    />
                  </label>
                </span>
                <span className={styles.group}>
                  <button type="button" title={t("richAlignStart")} aria-label={t("richAlignStart")} onClick={() => runCommand("justifyLeft")}>
                    ⇤
                  </button>
                  <button type="button" title={t("richAlignCenter")} aria-label={t("richAlignCenter")} onClick={() => runCommand("justifyCenter")}>
                    ⇔
                  </button>
                  <button type="button" title={t("richAlignEnd")} aria-label={t("richAlignEnd")} onClick={() => runCommand("justifyRight")}>
                    ⇥
                  </button>
                  <button type="button" title={t("richAlignJustify")} aria-label={t("richAlignJustify")} onClick={() => runCommand("justifyFull")}>
                    ≡
                  </button>
                </span>
                <span className={styles.group}>
                  <button type="button" title={t("richSubscript")} aria-label={t("richSubscript")} onClick={() => runCommand("subscript")}>
                    x₂
                  </button>
                  <button type="button" title={t("richSuperscript")} aria-label={t("richSuperscript")} onClick={() => runCommand("superscript")}>
                    x²
                  </button>
                  <button type="button" title={t("richCode")} aria-label={t("richCode")} onClick={() => runCommand("formatBlock", "code")}>
                    {"</>"}
                  </button>
                  <button type="button" title={t("richCodeBlock")} aria-label={t("richCodeBlock")} onClick={() => runCommand("formatBlock", "pre")}>
                    {"{ }"}
                  </button>
                  <button type="button" title={t("richClear")} aria-label={t("richClear")} onClick={() => runCommand("removeFormat")}>
                    ⌫
                  </button>
                </span>
                {pipingQuestions.length > 0 && (
                  <span className={styles.group}>
                    <select
                      aria-label={t("richPiping")}
                      value={pipingId}
                      onChange={(e) => setPipingId(e.target.value)}
                    >
                      <option value="">{t("richPipingPlaceholder")}</option>
                      {pipingQuestions.map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.label}
                        </option>
                      ))}
                    </select>
                    <button type="button" onClick={insertPiping} disabled={!pipingId}>
                      {"{{ }}"}
                    </button>
                  </span>
                )}
              </div>
              <div
                ref={surfaceRef}
                className={styles.surface}
                contentEditable
                role="textbox"
                aria-multiline="true"
                aria-label={t("richTabVisual")}
                dir={direction}
                data-empty={sanitized === "" || sanitized === "<p></p>" ? "true" : "false"}
                data-placeholder={t("richEmpty")}
                onInput={onVisualInput}
                onBlur={commitVisual}
                onKeyUp={(e) => {
                  const target = e.target as HTMLElement;
                  setTableActive(!!target.querySelector("table"));
                }}
                suppressContentEditableWarning
              />
              <p className={styles.plainNote}>{t("richPlainFallback")}</p>
            </div>
          )}

          {tab === "html" && (
            <div
              role="tabpanel"
              id={`rich-panel-${question.id}-html`}
              aria-labelledby={`rich-tab-${question.id}-html`}
            >
              <div className={styles.source}>
                <label>
                  <span className={styles.plainNote}>{t("htmlSource")}</span>
                  <textarea
                    dir="ltr"
                    aria-label={t("htmlSource")}
                    value={draft}
                    onChange={(e) => {
                      const value = e.target.value;
                      setDraft(value);
                      schedule(value);
                    }}
                    onBlur={() => flush().catch(() => {})}
                  />
                </label>
                <div className={styles.sourcePreview} aria-live="polite">
                  <span className={styles.plainNote}>{t("richPreview")}</span>
                  <QuestionContent text={question.question_text} html={sanitized} />
                </div>
              </div>
            </div>
          )}

          {stripped.length > 0 && (
            <div className={styles.warning} role="status">
              <strong>{t("richStrippedTitle")}</strong>
              <ul>
                {strippedLabels.map((label) => (
                  <li key={label}>{label}</li>
                ))}
              </ul>
            </div>
          )}
          {tooLong && (
            <p className={styles.error} role="alert">
              {t("richLimit")}
            </p>
          )}
          {error && (
            <p className={styles.error} role="alert">
              {error}
            </p>
          )}
          <div className={styles.notes}>
            <span className={styles.status} role="status">
              {status === "saving"
                ? t("richStatusSaving")
                : status === "saved"
                  ? t("richStatusSaved")
                  : status === "unsaved"
                    ? t("richStatusUnsaved")
                    : status === "error"
                      ? t("richStatusError", { message: error })
                      : ""}
            </span>
            <span className={styles.status} dir="ltr">
              {t("richChars", { count: draft.length, limit: MAX_HTML })}
            </span>
            <button
              type="button"
              className={styles.primary}
              disabled={applyDisabled}
              onClick={applyNow}
            >
              {t("richApply")}
            </button>
          </div>
        </div>
        <aside className={styles.previewPane} aria-label={t("richPreview")}>
          <h3>{t("richPreview")}</h3>
          <QuestionContent text={question.question_text} html={sanitized} />
        </aside>
      </div>
    </div>
  );
}

/**
 * Drop-in replacement for the builder's inline `HtmlQuestionEditor`: same
 * `{ question, save }` props, with optional piping questions.
 */
export function HtmlQuestionEditor(props: Props) {
  return <RichQuestionEditor {...props} />;
}
