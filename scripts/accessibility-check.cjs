#!/usr/bin/env node
/*
 * Keyboard/screen-reader smoke checks for the survey web app.
 *
 * Usage (from the repository root or frontend/):
 *   node scripts/accessibility-check.cjs --help
 *   node scripts/accessibility-check.cjs --dry-run
 *   E2E_BASE_URL=http://127.0.0.1:3000 \
 *   E2E_USERNAME=... E2E_PASSWORD=... \
 *   node scripts/accessibility-check.cjs
 *
 * Requires Playwright (installed in frontend/node_modules). The script never
 * starts the app; run it against an already running web (and API) server.
 * Reports are written to test-results/accessibility/report.{json,md}.
 * Exits non-zero when any violation or navigation error is found.
 */
"use strict";

const fs = require("node:fs");
const path = require("node:path");

const ROOT = path.resolve(__dirname, "..");
const OUTPUT = path.join(ROOT, "test-results", "accessibility");
const LOCALES = ["fa", "en", "fr"];
const ROUTES = ["/", "/login", "/surveys"];
const VIEWPORTS = [
  { name: "mobile 390x844", width: 390, height: 844 },
  { name: "desktop 1366x768", width: 1366, height: 768 },
];
const MOTION_MODES = [false, true];
const BASE_URL = (process.env.E2E_BASE_URL || "http://127.0.0.1:3000").replace(/\/+$/, "");
const { E2E_USERNAME, E2E_PASSWORD, E2E_CHANNEL } = process.env;

function usage() {
  console.log(`Accessibility smoke checks for the survey platform

Usage:
  node scripts/accessibility-check.cjs [options]

Options:
  --base <url>     Base URL of the running web app (default: E2E_BASE_URL or http://127.0.0.1:3000)
  --help           Show this help and exit
  --dry-run        Validate the check configuration without launching a browser
  --check-syntax   Alias of --dry-run

Environment:
  E2E_BASE_URL     Base URL of the running web app
  E2E_USERNAME     Editor account used to open the authenticated /surveys route
  E2E_PASSWORD     Password for E2E_USERNAME
  E2E_CHANNEL      Optional Playwright browser channel (for example "chrome")

Checks per page:
  - no horizontal overflow (scrollWidth <= innerWidth + 1)
  - every interactive control has an accessible name
  - images have alt attributes
  - form controls have labels
  - html lang/dir matches the locale (fa=rtl, en/fr=ltr)
  - no duplicate element ids
  - no console errors or page errors
  - the same checks under prefers-reduced-motion: reduce

Routes: /<locale>, /<locale>/login, /<locale>/surveys for fa, en and fr
Viewports: ${VIEWPORTS.map(viewport => viewport.name).join(", ")}

Reports: test-results/accessibility/report.json and report.md`);
}

function parseArgs(argv) {
  const options = { help: false, dryRun: false, base: BASE_URL };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--help" || arg === "-h") options.help = true;
    else if (arg === "--dry-run" || arg === "--check-syntax") options.dryRun = true;
    else if (arg === "--base") {
      const value = argv[index + 1];
      if (!value) throw new Error("--base requires a URL");
      options.base = value.replace(/\/+$/, "");
      index += 1;
    } else if (arg.startsWith("--base=")) {
      options.base = arg.slice("--base=".length).replace(/\/+$/, "");
    } else {
      throw new Error(`Unknown option: ${arg}`);
    }
  }
  return options;
}

function loadPlaywright() {
  try {
    return require("playwright");
  } catch (error) {
    const fallback = path.join(ROOT, "frontend", "node_modules", "playwright");
    try {
      return require(fallback);
    } catch {
      throw new Error(
        "Playwright is not installed. Run `npm ci` in frontend/ (and `npx playwright install chromium`).",
      );
    }
  }
}

function plan() {
  const matrix = [];
  for (const locale of LOCALES) {
    for (const route of ROUTES) {
      for (const viewport of VIEWPORTS) {
        for (const reducedMotion of MOTION_MODES) {
          matrix.push({
            locale,
            route: `/${locale}${route}`,
            authenticated: route === "/surveys",
            viewport: viewport.name,
            width: viewport.width,
            height: viewport.height,
            reducedMotion,
          });
        }
      }
    }
  }
  return matrix;
}

function dryRun(options) {
  const entries = plan();
  console.log(`Accessibility check configuration is valid.`);
  console.log(`Base URL: ${options.base}`);
  console.log(`Locales: ${LOCALES.join(", ")}`);
  console.log(`Routes per locale: ${ROUTES.map(route => `/<locale>${route}`).join(", ")}`);
  console.log(`Viewports: ${VIEWPORTS.map(viewport => viewport.name).join(", ")}`);
  console.log(`Reduced motion: ${MOTION_MODES.map(mode => (mode ? "reduce" : "no-preference")).join(", ")}`);
  console.log(`Planned page checks: ${entries.length}`);
  console.log(`Authenticated route credentials: ${E2E_USERNAME && E2E_PASSWORD ? "provided" : "missing (authenticated /surveys route will be skipped)"}`);
  console.log(`Report directory: ${path.relative(ROOT, OUTPUT)}`);
  return 0;
}

function collectChecks(locale) {
  // Runs in the page. Returns an array of violation objects.
  const violations = [];
  const expectedDir = locale === "fa" ? "rtl" : "ltr";
  const normalize = (value) => (value || "").replace(/\s+/g, " ").trim();
  const isVisible = (element) => {
    if (element.closest("[hidden]")) return false;
    const style = window.getComputedStyle(element);
    if (style.display === "none" || style.visibility === "hidden") return false;
    const rect = element.getBoundingClientRect();
    return rect.width > 0 || rect.height > 0;
  };
  const labelledByText = (element) => {
    const ids = (element.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean);
    return normalize(ids.map((id) => {
      const node = document.getElementById(id);
      return node ? node.textContent : "";
    }).join(" "));
  };
  const labelsText = (element) => normalize(
    Array.from(element.labels || []).map((label) => label.textContent || "").join(" "),
  );
  const explicitName = (element) => {
    const aria = normalize(element.getAttribute("aria-label"));
    if (aria) return aria;
    const labelledBy = labelledByText(element);
    if (labelledBy) return labelledBy;
    const title = normalize(element.getAttribute("title"));
    if (title) return title;
    return "";
  };
  const isFormControl = (element) => {
    const tag = element.tagName;
    if (tag === "SELECT" || tag === "TEXTAREA") return true;
    if (tag !== "INPUT") return false;
    const type = (element.getAttribute("type") || "text").toLowerCase();
    return !["hidden", "submit", "button", "reset", "image"].includes(type);
  };
  const snippet = (element) => element.outerHTML.slice(0, 180);

  // Document language and direction.
  const lang = document.documentElement.getAttribute("lang");
  const dir = document.documentElement.getAttribute("dir");
  if (lang !== locale) {
    violations.push({ type: "document-lang", message: `html lang is "${lang}" instead of "${locale}"` });
  }
  if (dir !== expectedDir) {
    violations.push({ type: "document-dir", message: `html dir is "${dir}" instead of "${expectedDir}"` });
  }

  // Horizontal overflow.
  if (document.documentElement.scrollWidth > window.innerWidth + 1) {
    violations.push({
      type: "horizontal-overflow",
      message: `scrollWidth ${document.documentElement.scrollWidth} exceeds viewport ${window.innerWidth}`,
    });
  }

  // Duplicate ids.
  const seen = new Map();
  document.querySelectorAll("[id]").forEach((element) => {
    const id = element.id;
    if (!id) return;
    seen.set(id, (seen.get(id) || 0) + 1);
  });
  seen.forEach((count, id) => {
    if (count > 1) {
      violations.push({ type: "duplicate-id", message: `id "${id}" appears ${count} times` });
    }
  });

  // Images need alt attributes.
  document.querySelectorAll("img").forEach((image) => {
    if (!image.hasAttribute("alt")) {
      violations.push({
        type: "image-missing-alt",
        message: "img element has no alt attribute",
        html: snippet(image),
      });
    }
  });

  // Interactive controls need accessible names; form controls need labels.
  const interactive = document.querySelectorAll("button, a, input, select, textarea");
  interactive.forEach((element) => {
    const tag = element.tagName.toLowerCase();
    if (tag === "input" && (element.getAttribute("type") || "").toLowerCase() === "hidden") return;
    if (!isVisible(element)) return;
    const explicit = explicitName(element);
    if (isFormControl(element)) {
      const label = labelsText(element);
      const name = explicit || label;
      if (!name) {
        violations.push({
          type: "unlabeled-form-control",
          message: `${tag} control has no label or accessible name`,
          html: snippet(element),
        });
      }
      return;
    }
    let name = explicit;
    if (!name && tag === "input") {
      name = normalize(element.getAttribute("value"));
    }
    if (!name) name = normalize(element.textContent);
    if (!name) {
      violations.push({
        type: "missing-accessible-name",
        message: `${tag} element has no accessible name`,
        html: snippet(element),
      });
    }
  });

  return violations;
}

async function checkPage(page, options) {
  const checks = [];
  const consoleErrors = [];
  const routes = options.routes || ROUTES;
  const onConsole = (message) => {
    if (message.type() !== "error") return;
    const location = message.location();
    consoleErrors.push(location && location.url ? `${message.text()} (${location.url})` : message.text());
  };
  const onPageError = (error) => consoleErrors.push(`pageerror: ${error.message}`);
  page.on("console", onConsole);
  page.on("pageerror", onPageError);
  try {
    for (const locale of LOCALES) {
      for (const route of routes) {
        const authenticated = route === "/surveys";
        if (authenticated && !options.canLogin) continue;
        for (const viewport of VIEWPORTS) {
          for (const reducedMotion of MOTION_MODES) {
            const label = `/${locale}${route}`;
            const entry = {
              locale,
              route: label,
              viewport: viewport.name,
              reducedMotion,
              status: "pass",
              violations: [],
              consoleErrors: [],
            };
            consoleErrors.length = 0;
            try {
              await page.setViewportSize({ width: viewport.width, height: viewport.height });
              await page.emulateMedia({ reducedMotion: reducedMotion ? "reduce" : "no-preference" });
              await page.goto(options.base + label, { waitUntil: "load", timeout: 30000 });
              await page.waitForLoadState("networkidle", { timeout: 10000 }).catch(() => {});
              await page.evaluate(() => (document.fonts && document.fonts.ready ? document.fonts.ready : null)).catch(() => {});
              await page.waitForTimeout(300);
              entry.url = page.url();
              entry.violations = await page.evaluate(collectChecks, locale);
              entry.consoleErrors = [...consoleErrors];
              if (entry.violations.length || entry.consoleErrors.length) entry.status = "fail";
              if (entry.status === "fail") {
                const slug = `${locale}-${route.replace(/\//g, "_") || "root"}-${viewport.width}-${reducedMotion ? "reduce" : "motion"}`;
                await page.screenshot({ path: path.join(OUTPUT, `failure-${slug}.png`), fullPage: false }).catch(() => {});
              }
            } catch (error) {
              entry.status = "error";
              entry.error = error.message;
            }
            checks.push(entry);
            console.log(`${entry.status === "pass" ? "PASS" : "FAIL"} ${entry.route} ${viewport.name} ${reducedMotion ? "reduce" : "motion"}`);
          }
        }
      }
    }
  } finally {
    page.off("console", onConsole);
    page.off("pageerror", onPageError);
  }
  return checks;
}

async function login(page, options) {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(options.base + "/en/login", { waitUntil: "load", timeout: 30000 });
  await page.locator("[name=username]").fill(E2E_USERNAME);
  await page.locator("[name=password]").fill(E2E_PASSWORD);
  await page.locator("form > button.pn-button").click();
  await page.waitForURL(/workspace/, { timeout: 20000 });
}

function writeReports(report) {
  fs.mkdirSync(OUTPUT, { recursive: true });
  fs.writeFileSync(path.join(OUTPUT, "report.json"), JSON.stringify(report, null, 2) + "\n", "utf8");
  const lines = [];
  lines.push("# Accessibility smoke checks");
  lines.push("");
  lines.push(`- Base URL: \`${report.baseUrl}\``);
  lines.push(`- Started: ${report.startedAt}`);
  lines.push(`- Finished: ${report.finishedAt}`);
  lines.push(`- Node: ${report.environment.node} on ${report.environment.platform}`);
  lines.push(`- Checks: ${report.checks.length} (passed: ${report.summary.passed}, failed: ${report.summary.failed}, errors: ${report.summary.errors})`);
  lines.push(`- DOM violations: ${report.summary.violations}`);
  lines.push(`- Console errors: ${report.summary.consoleErrors}`);
  if (report.skipped.length) {
    lines.push("");
    lines.push("## Skipped");
    for (const item of report.skipped) lines.push(`- ${item}`);
  }
  lines.push("");
  lines.push("## Results");
  lines.push("");
  lines.push("| Locale | Route | Viewport | Reduced motion | Status | Violations | Console errors |");
  lines.push("| --- | --- | --- | --- | --- | --- | --- |");
  for (const check of report.checks) {
    lines.push(`| ${check.locale} | \`${check.route}\` | ${check.viewport} | ${check.reducedMotion ? "reduce" : "no-preference"} | ${check.status} | ${check.violations.length} | ${check.consoleErrors.length} |`);
  }
  const failed = report.checks.filter((check) => check.status !== "pass");
  if (failed.length) {
    lines.push("");
    lines.push("## Details");
    for (const check of failed) {
      lines.push("");
      lines.push(`### ${check.route} · ${check.viewport} · ${check.reducedMotion ? "reduce" : "no-preference"}`);
      if (check.error) lines.push(`- Error: ${check.error}`);
      for (const violation of check.violations) {
        lines.push(`- ${violation.type}: ${violation.message}${violation.html ? ` \`${violation.html.replace(/`/g, "'")}\`` : ""}`);
      }
      for (const error of check.consoleErrors) lines.push(`- console: ${error}`);
    }
  }
  fs.writeFileSync(path.join(OUTPUT, "report.md"), lines.join("\n") + "\n", "utf8");
}

async function run(options) {
  const { chromium } = loadPlaywright();
  const startedAt = new Date().toISOString();
  const report = {
    baseUrl: options.base,
    startedAt,
    finishedAt: "",
    environment: {
      node: process.version,
      platform: `${process.platform} ${process.arch}`,
    },
    skipped: [],
    checks: [],
    summary: { passed: 0, failed: 0, errors: 0, violations: 0, consoleErrors: 0 },
  };
  const canLogin = Boolean(E2E_USERNAME && E2E_PASSWORD);
  if (!canLogin) {
    report.skipped.push("Authenticated route /<locale>/surveys skipped: set E2E_USERNAME and E2E_PASSWORD to include it.");
  }
  const browser = await chromium.launch({ channel: E2E_CHANNEL || undefined });
  try {
    const anonymous = await browser.newContext({ baseURL: options.base });
    const anonymousPage = await anonymous.newPage();
    report.checks.push(...await checkPage(anonymousPage, { base: options.base, canLogin: false }));
    await anonymous.close();

    if (canLogin) {
      const authenticated = await browser.newContext({ baseURL: options.base });
      const authenticatedPage = await authenticated.newPage();
      await login(authenticatedPage, options);
      report.checks.push(...await checkPage(authenticatedPage, {
        base: options.base, canLogin: true, routes: ["/surveys"],
      }));
      await authenticated.close();
    }
  } finally {
    await browser.close();
  }
  for (const check of report.checks) {
    if (check.status === "pass") report.summary.passed += 1;
    else if (check.status === "error") report.summary.errors += 1;
    else report.summary.failed += 1;
    report.summary.violations += check.violations.length;
    report.summary.consoleErrors += check.consoleErrors.length;
  }
  report.finishedAt = new Date().toISOString();
  writeReports(report);
  console.log(`\nChecks: ${report.checks.length}, DOM violations: ${report.summary.violations}, console errors: ${report.summary.consoleErrors}`);
  console.log(`Report: ${path.join(OUTPUT, "report.md")}`);
  return report.summary.failed === 0 && report.summary.errors === 0
    && report.summary.violations === 0 && report.summary.consoleErrors === 0 ? 0 : 1;
}

async function main() {
  let options;
  try {
    options = parseArgs(process.argv.slice(2));
  } catch (error) {
    console.error(error.message);
    console.error("Run with --help for usage.");
    return 2;
  }
  if (options.help) {
    usage();
    return 0;
  }
  if (options.dryRun) return dryRun(options);
  try {
    return await run(options);
  } catch (error) {
    console.error(error.stack || error.message);
    return 1;
  }
}

if (require.main === module) {
  main().then((code) => { process.exitCode = code; });
}

module.exports = { collectChecks, plan, parseArgs, LOCALES, ROUTES, VIEWPORTS, MOTION_MODES };
