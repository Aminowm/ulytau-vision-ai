// Скриншоты всех страниц для визуального аудита и отчёта.
// Запуск: node scripts/screenshots.mjs <baseURL> <outDir> [ru|kk] [user] [password]
// Стенд должен содержать ТОЛЬКО явно помеченные тестовые данные или разрешённую публичную запись.
import { chromium, devices } from "@playwright/test";
import { mkdirSync } from "node:fs";

const [base = "http://127.0.0.1:8765", out = "screens", lang = "ru", user = "admin", pass = "e2e-password-123", theme = "light", only = ""] =
  process.argv.slice(2);
const pick = only ? new Set(only.split(",")) : null;
mkdirSync(out, { recursive: true });

const ROUTES = [
  ["monitor", "/"],
  ["y-violations", "/yellow/violations"],
  ["y-card", "@violation"],
  ["y-visits", "/yellow/visits"],
  ["y-analytics", "/yellow/analytics"],
  ["p-sessions", "/parking/sessions"],
  ["p-detail", "@session"],
  ["p-analytics", "/parking/analytics"],
  ["recognitions", "/recognitions"],
  ["deliveries", "/deliveries"],
  ["cameras", "/admin/cameras"],
  ["zones", "@zones"],
  ["settings", "/admin/settings"],
  ["recipients", "/admin/recipients"],
  ["users", "/admin/users"],
];

async function resolve(page, path) {
  const api = (p) => page.evaluate((u) => fetch(u).then((r) => r.json()), p);
  if (path === "@violation") {
    const r = await api("/api/v1/yellow/violations?status=fixed&limit=1");
    return r.items?.[0] ? `/yellow/violations/${r.items[0].id}` : null;
  }
  if (path === "@session") {
    const r = await api("/api/v1/parking/sessions?status=closed&limit=1");
    const any = r.items?.[0] ?? (await api("/api/v1/parking/sessions?limit=1")).items?.[0];
    return any ? `/parking/sessions/${encodeURIComponent(any.id)}` : null;
  }
  if (path === "@zones") {
    const r = await api("/api/v1/cameras");
    return r.items?.[0] ? `/admin/cameras/${encodeURIComponent(r.items[0].id)}/zones` : null;
  }
  return path;
}

const browser = await chromium.launch();
const report = [];
for (const [name, ctxOpts] of [
  ["desktop", { viewport: { width: 1440, height: 900 } }],
  ["mobile", { ...devices["Pixel 7"] }],
]) {
  const ctx = await browser.newContext({ ...ctxOpts, locale: "ru-RU", timezoneId: "Asia/Almaty" });
  await ctx.addInitScript((th) => localStorage.setItem("uv.theme", th), theme);
  const page = await ctx.newPage();
  await page.goto(base + "/login");
  await page.getByRole("button", { name: lang === "kk" ? "Қазақша" : "Русский" }).click();
  await page.locator('input[autocomplete="username"]').fill(user);
  await page.locator('input[type="password"]').fill(pass);
  await page.locator('button[type="submit"]').click();
  await page.locator(".topbar").waitFor();
  for (const [id, raw] of ROUTES) {
    if (pick && !pick.has(id)) continue;
    const path = await resolve(page, raw);
    if (!path) continue;
    await page.goto(base + path);
    await page.waitForLoadState("networkidle").catch(() => {});
    await page.waitForTimeout(600);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    // Обрезанный текст: элементы, у которых содержимое шире видимой области без многоточия по замыслу.
    const clipped = await page.evaluate(() =>
      [...document.querySelectorAll(".content *")]
        .filter((el) => {
          const s = getComputedStyle(el);
          return (
            el.children.length === 0 &&
            el.textContent.trim() &&
            el.scrollWidth > el.clientWidth + 1 &&
            s.overflow !== "visible" &&
            s.textOverflow !== "ellipsis"
          );
        })
        .slice(0, 5)
        .map((el) => el.textContent.trim().slice(0, 40)),
    );
    const file = `${out}/${lang}-${theme}-${name}-${id}.png`;
    await page.screenshot({ path: file, fullPage: true });
    report.push({ file, overflow, clipped });
  }
  await ctx.close();
}
await browser.close();
for (const r of report) console.log(`${r.file}  hscroll=${r.overflow}  clipped=${JSON.stringify(r.clipped)}`);
