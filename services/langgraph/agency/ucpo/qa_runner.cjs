// Browser QA for a static export, run inside the UCPO sandbox (no network namespace).
// Pages are served by Playwright route fulfilment from the export directory on a reserved
// origin; any request to another origin is aborted and recorded. Writes one JSON result file.
// Usage: node qa_runner.cjs <config.json>
"use strict";
const crypto = require("crypto");
const fs = require("fs");
const path = require("path");

const ORIGIN = "http://amc-preview.invalid";
const TYPES = { ".html": "text/html; charset=utf-8", ".js": "application/javascript", ".css": "text/css",
  ".svg": "image/svg+xml", ".txt": "text/plain; charset=utf-8", ".json": "application/json", ".ico": "image/x-icon",
  ".woff2": "font/woff2", ".png": "image/png" };

async function serve(ctx, root, aborted) {
  await ctx.route("**/*", async (route) => {
    const u = new URL(route.request().url());
    if (u.origin !== ORIGIN) { aborted.push(u.href); return route.abort(); }
    let p = decodeURIComponent(u.pathname);
    if (p.endsWith("/")) p += "index.html";
    let f = path.resolve(root, "." + p);
    if (f !== root && !f.startsWith(root + path.sep)) return route.fulfill({ status: 403, body: "forbidden" });
    if (!fs.existsSync(f) && fs.existsSync(f + ".html")) f += ".html";
    if (!fs.existsSync(f) || !fs.statSync(f).isFile()) return route.fulfill({ status: 404, body: "not found" });
    return route.fulfill({ status: 200, body: fs.readFileSync(f), contentType: TYPES[path.extname(f)] || "application/octet-stream" });
  });
}

function collect() {
  const norm = (t) => (t || "").replace(/\s+/g, " ").trim();
  const evidence = {};
  for (const el of document.querySelectorAll("[data-req]")) {
    const id = el.getAttribute("data-req");
    // textContent, not innerText: copy is compared as authored, before CSS text-transform. Hidden copy does not count.
    const visible = el.tagName === "HTML" || el.tagName === "MAIN" || el.checkVisibility();
    let text;
    if (el.tagName === "HTML") text = el.getAttribute("lang") || "";
    else if (el.tagName === "MAIN") text = document.title;
    else if (el.tagName === "IMG") text = el.getAttribute("alt") || "";
    else if (el.tagName === "A") text = norm(el.textContent) + " -> " + (el.getAttribute("href") || "");
    else text = [...el.childNodes].map((n) => norm(n.textContent)).filter(Boolean).join(" | ");
    (evidence[id] = evidence[id] || []).push(visible ? text : "__hidden__:" + text);
  }
  const bgOf = (el) => {
    for (let n = el; n; n = n.parentElement) {
      const c = getComputedStyle(n).backgroundColor;
      if (c && c !== "transparent" && !/rgba\(.*,\s*0\)$/.test(c)) return c;
    }
    return "rgb(255, 255, 255)";
  };
  const colours = new Set();
  for (const el of document.body.querySelectorAll("*")) {
    const s = getComputedStyle(el);
    if (s.display === "none" || s.visibility === "hidden") continue;
    const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    if (own) colours.add(["text", s.color, bgOf(el), parseFloat(s.fontSize), parseInt(s.fontWeight, 10)].join("|"));
    if (parseFloat(s.borderTopWidth) > 0 && s.borderTopStyle !== "none")
      colours.add(["graphic", s.borderTopColor, bgOf(el.parentElement || el), 0, 0].join("|"));
  }
  const headings = [...document.querySelectorAll("h1,h2,h3,h4,h5,h6")].map((h) => parseInt(h.tagName[1], 10));
  const landmarks = {
    banner: document.querySelectorAll("body > header, [role=banner]").length,
    navigation: document.querySelectorAll("nav, [role=navigation]").length,
    main: document.querySelectorAll("main, [role=main]").length,
    contentinfo: document.querySelectorAll("body > footer, [role=contentinfo]").length,
  };
  const unnamedNav = [...document.querySelectorAll("nav")].filter((n) => !n.getAttribute("aria-label")).length;
  return { evidence, colours: [...colours].sort(), headings, landmarks, unnamedNav, title: document.title,
    lang: document.documentElement.lang, text: norm(document.body.innerText) };
}

function overflow() {
  const d = document.documentElement;
  return { scrollWidth: d.scrollWidth, innerWidth: window.innerWidth, overflow: d.scrollWidth > window.innerWidth + 1 };
}

function motion() {
  const slow = [];
  for (const el of document.querySelectorAll("*")) {
    const s = getComputedStyle(el);
    const durs = (s.transitionDuration + "," + s.animationDuration).split(",").map((v) => parseFloat(v) || 0);
    if (durs.some((v) => v > 0.01)) slow.push(el.tagName.toLowerCase() + "." + el.className);
  }
  return { animations: document.getAnimations().length, slow: slow.slice(0, 10), slowCount: slow.length,
    scrollBehavior: getComputedStyle(document.documentElement).scrollBehavior };
}

async function axeRun(page, axe) {
  await page.addScriptTag({ content: axe });
  return page.evaluate(async () => {
    const res = await window.axe.run(document, { runOnly: { type: "tag",
      values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"] }, resultTypes: ["violations"] });
    return { version: window.axe.version, violations: res.violations.map((v) => ({ id: v.id, impact: v.impact,
      nodes: v.nodes.length, sample: (v.nodes[0] && v.nodes[0].target.join(" ")) || "" })) };
  });
}

// ------------------------------------------------------------------ application journeys
// Steps are data compiled from the brief. Controls are found by their accessible name, storage is read from the
// browser and not from the page, and every expectation has a bounded wait.
const WAIT = 4000;

async function until(what, probe) {
  const end = Date.now() + WAIT;
  let last;
  do {
    last = await probe();
    if (last === true) return;
    await new Promise((r) => setTimeout(r, 40));
  } while (Date.now() < end);
  throw new Error(what + "; observed " + JSON.stringify(last).slice(0, 160));
}

const stored = (page, key) => page.evaluate((k) => window.localStorage.getItem(k), key);
const rowTexts = (page) => page.locator("[data-app-row]").evaluateAll((els) => els.map((e) =>
  [...e.querySelectorAll("dd")].map((d) => d.textContent)));
const field = (page, label) => page.getByLabel(label, { exact: true });
const button = (page, name) => page.getByRole("button", { name, exact: true });
const sees = (page, text) => until("text " + JSON.stringify(text) + " not visible",
  () => page.getByText(text, { exact: true }).first().isVisible());

const STEPS = {
  open: async (page, s, env) => { await page.goto(ORIGIN + env.route, { waitUntil: "networkidle" }); },
  reload: async (page) => { await page.reload({ waitUntil: "networkidle" }); },
  fill: async (page, s) => {
    const f = field(page, s.label);
    if (s.kind === "choice") await f.selectOption({ label: s.value }, { timeout: WAIT }); else await f.fill(s.value, { timeout: WAIT });
  },
  click: async (page, s) => { await button(page, s.name).click({ timeout: WAIT }); },
  rows: async (page, s) => until("expected " + s.count + " entries", async () => {
    const n = (await rowTexts(page)).length; return n === s.count || n; }),
  row_has: async (page, s) => until("no entry shows " + JSON.stringify(s.texts), async () => {
    const rows = await rowTexts(page); return rows.some((r) => s.texts.every((t) => r.includes(t))) || rows; }),
  absent: async (page, s) => until("an entry still shows " + JSON.stringify(s.text), async () => {
    const rows = await rowTexts(page); return !rows.some((r) => r.includes(s.text)) || rows; }),
  text: (page, s) => sees(page, s.text),
  status: async (page, s) => until("status is not " + JSON.stringify(s.text), async () => {
    const t = await page.getByRole("status").textContent(); return t === s.text || t; }),
  value: async (page, s) => until(s.label + " does not hold " + JSON.stringify(s.value), async () => {
    const v = await field(page, s.label).inputValue(); return v === s.value || v; }),
  focused: async (page, s) => until(s.name + " is not focused", () => button(page, s.name).evaluate((e) => e === document.activeElement)),
  field_focused: async (page, s) => until(s.label + " is not focused", () => field(page, s.label).evaluate((e) => e === document.activeElement)),
  heading_focused: async (page, s) => until("focus is not on " + JSON.stringify(s.text), () => page.evaluate((text) => {
    const e = document.activeElement; return (/^H[1-6]$/.test(e.tagName) && e.textContent === text) || e.tagName; }, s.text)),
  invalid: async (page, s) => until(s.label + " is not refused, explained and focused", () => field(page, s.label).evaluate((e) => {
    const error = (e.getAttribute("aria-describedby") || "").split(" ").map((id) => document.getElementById(id))
      .find((n) => n && n.id.endsWith("-error"));
    const got = { invalid: e.getAttribute("aria-invalid"), explained: !!error && error.checkVisibility() && !!error.textContent.trim(),
      focused: e === document.activeElement };
    return (got.invalid === "true" && got.explained && got.focused) || got;
  })),
  stored: async (page, s) => until("storage does not hold " + s.count + " entries", async () => {
    const raw = await stored(page, s.key); return (raw === null ? null : JSON.parse(raw).length) === s.count || raw; }),
  raw: async (page, s) => until("stored bytes changed", async () => { const r = await stored(page, s.key); return r === s.value || r; }),
  seed: async (page, s) => {
    await page.evaluate(([k, v]) => window.localStorage.setItem(k, v), [s.key, s.value]);
    await page.reload({ waitUntil: "networkidle" });
  },
  refuse_storage: async (page) => { await page.evaluate(() => {
    Storage.prototype.setItem = () => { throw new DOMException("refused", "QuotaExceededError"); }; }); },
  type_form: async (page, s) => {
    for (let i = 0; i < 40 && !(await field(page, s.entries[0].label).evaluate((e) => e === document.activeElement)); i++)
      await page.keyboard.press("Tab");
    for (const e of s.entries) {
      if (!(await field(page, e.label).evaluate((n) => n === document.activeElement))) throw new Error("Tab did not reach " + e.label);
      if (e.kind === "date") {
        const [y, m, d] = e.value.split("-");
        await page.keyboard.type(m + d + y);  // en-US segments: the runner sets that locale
      } else await page.keyboard.type(e.value);
      for (let i = 0; i < 6 && await field(page, e.label).evaluate((n) => n === document.activeElement); i++)
        await page.keyboard.press("Tab");  // a date field has several stops of its own
    }
    if (!(await page.evaluate(() => document.activeElement.getAttribute("type") === "submit"))) throw new Error("Tab did not reach the save button");
    await page.keyboard.press("Enter");
  },
  audit: async (page, s, env) => {
    const axe = await axeRun(page, env.axe);
    const colours = (await page.evaluate(collect)).colours;
    await page.setViewportSize({ width: 320, height: 900 });
    await page.waitForTimeout(50);
    env.audits.push({ state: s.state, violations: axe.violations, colours, overflow: await page.evaluate(overflow) });
    await page.setViewportSize({ width: 1280, height: 900 });
  },
};

async function runJourney(browser, root, axe, journey) {
  const out = { id: journey.id, ok: false, steps: 0, detail: "", audits: [], console: [], aborted: [] };
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, locale: "en-US" });
  try {
    await serve(ctx, root, out.aborted);
    const page = await ctx.newPage();
    page.on("console", (m) => { if (m.type() === "error") out.console.push(m.text().slice(0, 300)); });
    page.on("pageerror", (e) => out.console.push("pageerror: " + String(e).slice(0, 300)));
    for (const step of journey.steps) {
      if (!Object.hasOwn(STEPS, step.op)) throw new Error("unknown step " + step.op);
      await STEPS[step.op](page, step, { route: journey.route, axe, audits: out.audits });
      out.steps++;
    }
    out.ok = journey.steps.length > 0;
  } catch (e) {
    const step = journey.steps[out.steps];
    out.detail = "step " + (out.steps + 1) + " " + (step ? step.op : "") + ": " + String(e.message || e).split("\n")[0].slice(0, 240);
  } finally { await ctx.close(); }
  return out;
}

async function main() {
  const cfg = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
  const root = path.resolve(cfg.out_dir);
  const { chromium } = require(cfg.playwright_module);
  const browser = await chromium.launch({ args: ["--no-sandbox"] });
  const axe = fs.readFileSync(cfg.axe_path, "utf8");
  const result = { browser: { name: "chromium", version: browser.version() }, routes: {}, aborted: [] };
  const shots = {};
  try {
    for (const route of cfg.routes) {
      const r = { status: null, console: [], viewports: {} };
      const aborted = [];
      const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
      await serve(ctx, root, aborted);
      const page = await ctx.newPage();
      page.on("console", (m) => { if (m.type() === "error") r.console.push(m.text().slice(0, 300)); });
      page.on("pageerror", (e) => r.console.push("pageerror: " + String(e).slice(0, 300)));
      const resp = await page.goto(ORIGIN + route, { waitUntil: "networkidle" });
      r.status = resp ? resp.status() : null;
      r.dom = await page.evaluate(collect);
      r.images = (await page.evaluate(() => [...document.images].map((i) => ({ src: i.getAttribute("src") || "",
        ok: i.complete && i.naturalWidth > 0, req: i.getAttribute("data-req") })))).map((i) => {
        // The bytes served for this image are the file under the export root; hash those, not a claim from the page.
        const f = path.resolve(root, "." + new URL(i.src, ORIGIN + route).pathname);
        const inside = f.startsWith(root + path.sep) && fs.existsSync(f);
        return { ...i, sha256: inside ? crypto.createHash("sha256").update(fs.readFileSync(f)).digest("hex") : null };
      });
      r.axe = await axeRun(page, axe);
      // Exercise links in a second page so clicks do not disturb screenshot/keyboard evidence.
      // Route fulfilment still applies and every non-local request is aborted and recorded.
      const clickPage = await ctx.newPage();
      clickPage.on("console", (m) => { if (m.type() === "error") r.console.push(m.text().slice(0, 300)); });
      clickPage.on("pageerror", (e) => r.console.push("pageerror: " + String(e).slice(0, 300)));
      const ctas = await page.locator('a[data-req$=".cta"]').evaluateAll((els) =>
        els.map((el) => ({ href: el.getAttribute("href"), req: el.getAttribute("data-req") })));
      r.cta_interactions = [];
      for (let i = 0; i < ctas.length; i++) {
        const item = ctas[i];
        try {
          const target = new URL(item.href, ORIGIN + route);
          if (target.origin !== ORIGIN) throw new Error("external CTA");
          await clickPage.goto(ORIGIN + route, { waitUntil: "domcontentloaded" });
          await clickPage.locator('a[data-req$=".cta"]').nth(i).click({ timeout: 5000 });
          await clickPage.waitForURL((u) => u.pathname === target.pathname && u.hash === target.hash, { timeout: 5000 });
          const targetPresent = !target.hash || await clickPage.evaluate((id) => {
            const el = document.getElementById(id); return !!el && el.checkVisibility();
          }, decodeURIComponent(target.hash.slice(1)));
          r.cta_interactions.push({ ...item, ok: targetPresent, detail: targetPresent ? "target reached" : "anchor missing or hidden" });
        } catch (e) { r.cta_interactions.push({ ...item, ok: false, detail: String(e).slice(0, 200) }); }
      }
      if (route === "/") {
        const nav = await page.locator("nav a").evaluateAll((els) => els.map((el) => ({
          href: el.getAttribute("href"), req: el.getAttribute("data-req")
        })));

        r.nav_interactions = [];
        for (let i = 0; i < nav.length; i++) {
          const item = nav[i];
          try {
            const target = new URL(item.href, ORIGIN + route);
            if (target.origin !== ORIGIN) throw new Error("external navigation");
            await clickPage.goto(ORIGIN + route, { waitUntil: "domcontentloaded" });
            await clickPage.locator("nav a").nth(i).click({ timeout: 5000 });
            await clickPage.waitForURL((u) => u.pathname === target.pathname, { timeout: 5000 });
            const main = await clickPage.locator("main[data-page]").count();
            r.nav_interactions.push({ ...item, ok: main === 1, detail: main === 1 ? "page reached" : "main missing" });
          } catch (e) { r.nav_interactions.push({ ...item, ok: false, detail: String(e).slice(0, 200) }); }
        }
      }
      await clickPage.close();
      // Keyboard: the first stop must be the skip link, and every stop must show a visible indicator.
      const stops = [];
      for (let i = 0; i < 30; i++) {
        await page.keyboard.press("Tab");
        const d = await page.evaluate(() => {
          const el = document.activeElement;
          if (!el || el === document.body) return null;
          const s = getComputedStyle(el);
          const r = el.getBoundingClientRect();
          return { tag: el.tagName.toLowerCase(), cls: el.className || "", href: el.getAttribute("href") || "",
            outline: s.outlineStyle !== "none" && parseFloat(s.outlineWidth) >= 2, shadow: s.boxShadow !== "none",
            inView: r.bottom > 0 && r.right > 0 && r.top < window.innerHeight + 2000 };
        });
        if (!d) break;
        if (stops.length && d.href === stops[0].href && d.cls === stops[0].cls) break;
        stops.push(d);
      }
      r.keyboard = stops;
      for (const vp of cfg.viewports) {
        await page.setViewportSize({ width: vp, height: 900 });
        await page.waitForTimeout(50);
        r.viewports[String(vp)] = await page.evaluate(overflow);
        const file = path.join(cfg.evidence_dir, (route === "/" ? "index" : route.replace(/\//g, "")) + "@" + vp + ".png");
        await page.screenshot({ path: file, fullPage: true });
        shots[route + "@" + vp] = file;
      }
      await page.setViewportSize({ width: 1280, height: 900 });
      await page.evaluate(() => { document.documentElement.style.fontSize = "200%"; });
      await page.waitForTimeout(50);
      r.zoom_text_200 = await page.evaluate(overflow);
      await page.evaluate(() => { document.documentElement.style.fontSize = ""; });
      await page.setViewportSize({ width: 640, height: 450 });
      r.zoom_page_200 = await page.evaluate(overflow);
      await ctx.close();

      const rctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, reducedMotion: "reduce" });
      await serve(rctx, root, aborted);
      const rpage = await rctx.newPage();
      await rpage.goto(ORIGIN + route, { waitUntil: "networkidle" });
      r.reduced_motion = await rpage.evaluate(motion);
      await rctx.close();
      const mctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, reducedMotion: "no-preference" });
      await serve(mctx, root, aborted);
      const mpage = await mctx.newPage();
      await mpage.goto(ORIGIN + route, { waitUntil: "networkidle" });
      r.default_motion = await mpage.evaluate(motion);
      await mctx.close();
      r.aborted = aborted;
      result.routes[route] = r;
    }
    result.journeys = [];
    for (const journey of cfg.journeys || []) result.journeys.push(await runJourney(browser, root, axe, journey));
  } finally {
    await browser.close();
  }
  result.screenshots = shots;
  fs.writeFileSync(cfg.result_path, JSON.stringify(result));
}

main().catch((e) => { console.error("QA_RUNNER_ERROR " + (e && e.stack ? e.stack : e)); process.exit(1); });
