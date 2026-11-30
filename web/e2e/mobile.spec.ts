// Кабинет получателя и карточка (переход из письма) должны быть удобны с телефона (MASTER_PLAN §9.1 п.6).
import { expect, test } from "@playwright/test";

test("кабинет на телефоне: без горизонтальной прокрутки страницы", async ({ page }) => {
  await page.goto("/login");
  await page.locator('input[autocomplete="username"]').fill("recipient");
  await page.locator('input[type="password"]').fill("e2e-password-123");
  await page.locator('button[type="submit"]').click();
  await expect(page).toHaveURL(/\/cabinet/);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
  await page.getByRole("button", { name: "menu" }).click();
  await expect(page.locator(".sidebar")).toBeInViewport();
});

// M3: основные страницы оператора и администратора без горизонтальной прокрутки на телефоне
test("телефон: монитор, журналы, аналитика, администрирование — без горизонтальной прокрутки", async ({ page }) => {
  await page.goto("/login");
  await page.locator('input[autocomplete="username"]').fill("admin");
  await page.locator('input[type="password"]').fill("e2e-password-123");
  await page.locator('button[type="submit"]').click();
  await expect(page.locator(".topbar")).toBeVisible();
  for (const path of ["/", "/yellow/violations", "/yellow/visits", "/yellow/analytics", "/parking/sessions", "/parking/analytics",
    "/recognitions", "/deliveries", "/admin/cameras", "/admin/settings", "/admin/recipients", "/admin/users"]) {
    await page.goto(path);
    await expect(page.locator("h1")).toBeVisible();
    await page.waitForLoadState("networkidle");
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, path).toBeLessThanOrEqual(1);
  }
  // строки журнала на телефоне — карточки с подписями полей
  await page.goto("/yellow/violations");
  await expect(page.locator("table.cards thead")).toBeHidden();
  await expect(page.locator("table.cards td[data-label]").first()).toBeVisible();
});

// M6: Content-Security-Policy не ломает интерфейс — без нарушений CSP в консоли на основных страницах
test("CSP: нет нарушений политики на монитор, журналах и карточке", async ({ page }) => {
  const violations: string[] = [];
  page.on("console", (m) => { if (/Content Security Policy|CSP/i.test(m.text())) violations.push(m.text()); });
  page.on("pageerror", (e) => violations.push(String(e)));
  await page.goto("/login");
  await page.locator('input[autocomplete="username"]').fill("admin");
  await page.locator('input[type="password"]').fill("e2e-password-123");
  await page.locator('button[type="submit"]').click();
  await expect(page.locator(".topbar")).toBeVisible();
  for (const path of ["/", "/yellow/violations", "/yellow/analytics", "/parking/sessions"]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
  }
  await page.goto("/yellow/violations");
  await page.locator("tbody tr.clickable").first().click();
  await expect(page.locator(".evidence img").first()).toBeVisible();
  expect(violations).toEqual([]);
});
