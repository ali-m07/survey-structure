/**
 * Pure helpers for the rich question editor. Kept DOM-free so the Node test
 * harness in tests/richText.cjs can exercise them directly.
 */

/** Codes are locale-agnostic; the editor maps them to localized messages. */
export type StrippedCode =
  | "script"
  | "handler"
  | "javascriptUrl"
  | "iframe"
  | "object"
  | "embed"
  | "img"
  | "unsupportedTag";

const STRIPPED_PATTERNS: { code: StrippedCode; pattern: RegExp }[] = [
  { code: "script", pattern: /<\s*script\b/i },
  { code: "iframe", pattern: /<\s*iframe\b/i },
  { code: "object", pattern: /<\s*object\b/i },
  { code: "embed", pattern: /<\s*embed\b/i },
  { code: "img", pattern: /<\s*img\b/i },
  // Event handlers only count as tag attributes (avoids prose like "one = 1").
  { code: "handler", pattern: /<[^>]*[\s<]on[a-z]+\s*=/i },
  // javascript: URLs in attributes, or as the start of a value.
  { code: "javascriptUrl", pattern: /(?:href|src)\s*=\s*["']?\s*javascript\s*:/i },
];

/** Tags outside the shared server/client allowlist. */
const ALLOWED_TAGS = new Set([
  "p",
  "br",
  "h2",
  "h3",
  "h4",
  "strong",
  "b",
  "em",
  "i",
  "u",
  "s",
  "span",
  "div",
  "blockquote",
  "ul",
  "ol",
  "li",
  "a",
  "table",
  "thead",
  "tbody",
  "tr",
  "th",
  "td",
  "hr",
  "code",
  "pre",
  "sub",
  "sup",
]);

/** Normalize whitespace so sanitizer diffs are stable across platforms. */
export function normalizeForSanitizerCompare(html: string): string {
  return html.replace(/\r\n?/g, "\n").trim();
}

/**
 * List constructs that the sanitizer removes or neutralizes. Pure regex based,
 * never touches the DOM, and never flags supported formatting markup.
 */
export function strippedConstructs(input: string): StrippedCode[] {
  const text = normalizeForSanitizerCompare(input);
  if (!text) return [];
  const found: StrippedCode[] = [];
  const add = (code: StrippedCode) => {
    if (!found.includes(code)) found.push(code);
  };
  for (const { code, pattern } of STRIPPED_PATTERNS) {
    if (pattern.test(text)) add(code);
  }
  // Unsupported element tags (attributes are covered by the patterns above).
  const tagPattern = /<\s*\/?\s*([a-z][a-z0-9]*)\b/gi;
  let match: RegExpExecArray | null;
  while ((match = tagPattern.exec(text))) {
    const name = match[1].toLowerCase();
    if (!ALLOWED_TAGS.has(name) && !["script", "iframe", "object", "embed", "img"].includes(name)) {
      add("unsupportedTag");
    }
  }
  return found;
}

/** Escape plain question wording for seeding the visual editor. */
export function escapePlainText(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/** Strip every tag (used to compare sanitizer input with its output). */
export function textOf(html: string): string {
  return html
    .replace(/<[^>]*>/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/** True when sanitizing visibly changed the markup or removed constructs. */
export function sanitizerRemovedContent(input: string, sanitized: string): boolean {
  const a = normalizeForSanitizerCompare(input);
  const b = normalizeForSanitizerCompare(sanitized);
  if (a === b) return false;
  return (
    strippedConstructs(a).length > 0 ||
    textOf(a).toLowerCase() !== textOf(b).toLowerCase()
  );
}

/** Validation for a user-entered link target; only http/https are accepted. */
export function normalizeLinkUrl(raw: string): string | null {
  const value = raw.trim();
  if (!value) return null;
  if (/^https?:\/\//i.test(value)) return value;
  if (/^www\./i.test(value)) return `https://${value}`;
  return null;
}
