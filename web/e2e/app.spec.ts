// Браузерные сценарии по TEST_PLAN «E2E UI»: вход kk/ru, роли, журналы, карточка, зоны, экспорт.
// Данные стенда — ЯВНО ПОМЕЧЕННЫЕ тестовые (synthetic), не результаты ИИ.
import { expect, test, type Page } from "@playwright/test";

const PASSWORD = "e2e-password-123";

async function login(page: Page, user: string, lang: "ru" | "kk" = "ru") {
  await page.goto("/login");
  await page.getByRole("button", { name: lang === "kk" ? "Қазақша" : "Русский" }).click();
  await page.locator('input[autocomplete="username"]').fill(user);
  await page.locator('input[type="password"]').fill(PASSWORD);
  await page.locator('button[type="submit"]').click();
  await expect(page.locator(".topbar")).toBeVisible();
}

test("неверный пароль — понятная ошибка, без входа", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
  await page.locator('input[autocomplete="username"]').fill("admin");
  await page.locator('input[type="password"]').fill("wrong-password");
  await page.locator('button[type="submit"]').click();
  await expect(page.getByRole("alert")).toContainText("Неверный логин или пароль");
});

test("оператор: монитор, тестовые данные помечены, лента в эфире", async ({ page }) => {
  await login(page, "operator");
  await expect(page.getByRole("heading", { name: "Монитор" })).toBeVisible();
  await expect(page.getByText("Лента оповещений")).toBeVisible();
  await expect(page.locator(".feed li").first()).toBeVisible();
  await expect(page.locator(".b-test").first()).toBeVisible();
  await expect(page.getByText("в эфире")).toBeVisible({ timeout: 10_000 });
  // оператору не доступны административные разделы
  await expect(page.getByRole("link", { name: "Пользователи" })).toHaveCount(0);
});

test("журнал нарушений: фильтр, поиск, карточка с хронологией и кадрами, XLSX", async ({ page }) => {
  await login(page, "operator");
  await page.getByRole("link", { name: "Журнал нарушений" }).click();
  await expect(page.getByRole("heading", { name: "Журнал нарушений" })).toBeVisible();
  await expect(page.getByRole("note")).toContainText("не реальные события");
  await page.locator("select").first().selectOption("fixed");
  await expect(page).toHaveURL(/status=fixed/);
  const rows = page.locator("tbody tr");
  await expect(rows.first()).toBeVisible();
  await expect(rows.first().getByText("зафиксировано")).toBeVisible();
  // поиск по номеру первой строки, введённому кириллическими двойниками (Т→T) и с пробелами
  const plate = (await rows.first().locator(".plate").innerText()).trim(); // напр. 101TST02
  const typed = `${plate.slice(0, 3)} ${plate.slice(3, 6).replaceAll("T", "т")} ${plate.slice(6)}`;
  await page.getByPlaceholder("Например, 123ABC02").fill(typed);
  await expect(page).toHaveURL(/plate=/);
  await expect(rows.first()).toContainText(plate);
  await rows.first().click();
  await expect(page.getByRole("heading", { name: /Карточка нарушения №\d+/ })).toBeVisible();
  await expect(page.getByText("Хронология")).toBeVisible();
  await expect(page.getByText("Момент обнаружения").first()).toBeVisible();
  await expect(page.getByText("Момент фиксации").first()).toBeVisible();
  const img = page.locator(".evidence img").first();
  await expect(img).toBeVisible();
  // D4: ждём фактической загрузки JPEG, а не только появления <img> в DOM
  await expect.poll(() => img.evaluate((el: HTMLImageElement) => (el.complete ? el.naturalWidth : 0)), { timeout: 10_000 }).toBeGreaterThan(0);
  const dl = page.waitForEvent("download");
  await page.getByRole("link", { name: "Выгрузить в Excel" }).click();
  expect((await dl).suggestedFilename()).toMatch(/^violation-\d+\.xlsx$/);
  // M3: разметка AI из события того же кадра (у тестовых данных — помеченная рамка заглушки), её можно скрыть
  await expect(page.getByTestId("ai-vehicle").first()).toBeAttached();
  await expect(page.getByText(/контракт CV v1 не передаёт/)).toBeVisible();
  await page.getByRole("button", { name: /Разметка AI/ }).click();
  await expect(page.getByTestId("ai-overlay")).toHaveCount(0);
  await page.getByRole("button", { name: /Разметка AI/ }).click();
  // увеличение кадра и закрытие
  await page.getByRole("button", { name: /увеличить/ }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.getByRole("dialog").click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("аналитика Y: KPI с n/N, графики, таблица, сводный отчёт", async ({ page }) => {
  await login(page, "operator");
  await page.getByRole("link", { name: "Аналитика" }).click();
  await expect(page.getByRole("heading", { name: "Аналитика нарушений" })).toBeVisible();
  await expect(page.getByText("Доля устранённых вовремя")).toBeVisible();
  await expect(page.locator(".kpi .sub").filter({ hasText: /\d+ \/ \d+/ }).first()).toBeVisible();
  await page.locator(".seg").getByRole("button", { name: "Неделя" }).click();
  await expect(page).toHaveURL(/granularity=week/);
  await page.getByRole("button", { name: "Таблица" }).first().click();
  await expect(page.locator("table").first()).toBeVisible();
  const dl = page.waitForEvent("download");
  await page.getByRole("link", { name: "Сводный отчёт (Excel)" }).click();
  expect((await dl).suggestedFilename()).toMatch(/yellow-summary-\d+\.xlsx/);
});

test("журнал парковки: суммы, статус отправки, прозрачный расчёт, выгрузка", async ({ page }) => {
  await login(page, "operator");
  await page.getByRole("link", { name: "Журнал парковки" }).click();
  await expect(page.getByRole("heading", { name: "Журнал платной парковки" })).toBeVisible();
  const paid = page.locator("tbody tr").filter({ hasText: "завершена" }).filter({ hasText: /[1-9]\d* ₸/ }).first();
  await expect(paid).toBeVisible();
  await expect(paid.locator(".badge").last()).toBeVisible();
  await paid.click();
  await expect(page.getByText("Расчёт суммы")).toBeVisible();
  await expect(page.getByText("Сумма пересчитана сервером и совпадает с записанной")).toBeVisible();
  await expect(page.getByText("Въезд", { exact: true }).first()).toBeVisible();
  await page.goBack();
  const dl = page.waitForEvent("download");
  await page.getByRole("link", { name: "Выгрузить в Excel" }).click();
  expect((await dl).suggestedFilename()).toMatch(/parking-\d+\.xlsx/);
});

test("администратор: редактор зон — создать, изменить, удалить; пересечение запрещено", async ({ page }) => {
  await login(page, "admin");
  await page.locator(".nav").getByRole("link", { name: "Камеры и зоны" }).click();
  await page.locator("tr", { hasText: "test-y-01" }).getByRole("link", { name: "Разметить зоны" }).click();
  await expect(page.getByRole("heading", { name: /Редактор зон/ })).toBeVisible();
  const stage = page.locator(".zone-stage svg");
  await expect(page.locator(".zone-stage img")).toBeVisible();
  const box = (await stage.boundingBox())!;
  const at = (x: number, y: number) => ({ x: box.x + box.width * x, y: box.y + box.height * y });

  // новая зона — линия с полосой в свободной части кадра
  await page.getByRole("button", { name: "Новая зона" }).click();
  await page.getByLabel("Название зоны *").fill("E2E линия");
  for (const [x, y] of [[0.1, 0.25], [0.5, 0.22]]) {
    const p = at(x, y);
    await page.mouse.click(p.x, p.y);
  }
  await expect(page.getByText("Вершин: 2")).toBeVisible();
  await page.getByRole("button", { name: "Сохранить" }).click();
  await expect(page.getByText(/Сохранено · версия 1/)).toBeVisible();
  await expect(page.locator(".zone-list li", { hasText: "E2E линия" })).toBeVisible();

  // правка: ширина полосы → версия 2
  await page.locator('input[type="range"]').fill("0.1");
  await page.getByRole("button", { name: "Сохранить" }).click();
  await expect(page.getByText(/Сохранено · версия 2/)).toBeVisible();

  // пересекающаяся зона отклоняется сервером с понятным сообщением
  await page.getByRole("button", { name: "Новая зона" }).click();
  await page.getByLabel("Название зоны *").fill("E2E пересечение");
  await page.getByRole("button", { name: "Участок (полигон)" }).click();
  for (const [x, y] of [[0.1, 0.6], [0.5, 0.6], [0.5, 0.8], [0.1, 0.8]]) {
    const p = at(x, y);
    await page.mouse.click(p.x, p.y);
  }
  await page.getByRole("button", { name: "Сохранить" }).click();
  await expect(page.locator(".banner-error")).toContainText("Пересекается с зоной");

  // удаление
  await page.getByRole("button", { name: "Отмена" }).click();
  await page.locator(".zone-list li", { hasText: "E2E линия" }).click();
  page.once("dialog", (d) => void d.accept());
  await page.getByRole("button", { name: "Удалить" }).click();
  await expect(page.locator(".zone-list li", { hasText: "E2E линия" })).toHaveCount(0);
});

test("администратор: настройки N и время на устранение сохраняются с версией", async ({ page }) => {
  await login(page, "admin");
  await page.getByRole("link", { name: "Параметры" }).click();
  const n = page.getByLabel(/Порог обнаружения N/);
  await expect(n).toHaveValue("120");
  // Версия считается относительно текущей: тест не зависит от предыдущих прогонов на том же стенде
  const head = page.locator("form").first().locator(".card-head");
  const before = Number((await head.innerText()).match(/версия (\d+)/)![1]);
  await n.fill("90");
  await page.locator("form").first().getByRole("button", { name: "Сохранить" }).click();
  await expect(page.locator("form").first().getByText("Сохранено")).toBeVisible();
  await n.fill("120");
  await page.locator("form").first().getByRole("button", { name: "Сохранить" }).click();
  await expect(head).toContainText(`версия ${before + 2}`);
});

test("сотрудник по штрафам: очередь карточек, решение, нет доступа к парковке", async ({ page }) => {
  await login(page, "inspector");
  await expect(page).toHaveURL(/\/yellow\/queue/);
  await expect(page.getByRole("heading", { name: "Очередь карточек" })).toBeVisible();
  await page.locator("tbody tr").first().click();
  await page.getByLabel("Комментарий").fill("E2E проверка");
  await page.getByRole("button", { name: "Подтвердить" }).click();
  await expect(page.getByText("Решение: подтверждено")).toBeVisible();
  await page.goto("/parking/sessions");
  await expect(page).toHaveURL(/\/yellow\/queue/);
});

test("получатель: личный кабинет на казахском, без журналов оператора", async ({ page, request }) => {
  await login(page, "recipient", "kk");
  await expect(page).toHaveURL(/\/cabinet/);
  await expect(page.getByRole("heading", { name: "Менің тұрақтарым" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Бұзушылықтар журналы" })).toHaveCount(0);
  // API: оператор журнал получателю недоступен
  const r = await page.request.get("/api/v1/parking/sessions");
  expect(r.status()).toBe(403);
  // без входа — 401
  expect((await request.get("/api/v1/yellow/violations")).status()).toBe(401);
});

test("переключение kk/ru меняет весь интерфейс и запоминается", async ({ page }) => {
  await login(page, "operator");
  await page.getByRole("button", { name: "ҚАЗ" }).click();
  await expect(page.getByRole("link", { name: "Бұзушылықтар журналы" })).toBeVisible();
  await expect(page.getByText("Хабарламалар таспасы")).toBeVisible();
  await page.reload();
  await expect(page.getByRole("link", { name: "Бұзушылықтар журналы" })).toBeVisible();
  await page.getByRole("button", { name: "РУС" }).click();
  await expect(page.getByRole("link", { name: "Журнал нарушений" })).toBeVisible();
});

test("прямая ссылка на карточку (как из письма) требует входа и возвращает на неё", async ({ page }) => {
  await page.goto("/yellow/violations/1");
  await expect(page).toHaveURL(/\/login/);
  await login(page, "operator");
  await expect(page).toHaveURL(/\/yellow\/violations\/1$/);
});

test("Y2: в журнале визитов у каждого визита, включая проезд, открываются кадры", async ({ page }) => {
  await login(page, "operator");
  await page.locator(".nav").getByRole("link", { name: "Визиты в зоны" }).click();
  await page.locator("select").first().selectOption("passed");
  const row = page.locator("tbody tr.clickable").first();
  await expect(row).toContainText("проезд");
  await row.click();
  await expect(row).toHaveAttribute("aria-expanded", "true");
  const img = page.locator(".evidence img").first();
  await expect(img).toBeVisible();
  // D4: ждём фактической загрузки JPEG, а не только появления <img> в DOM
  await expect.poll(() => img.evaluate((el: HTMLImageElement) => (el.complete ? el.naturalWidth : 0)), { timeout: 10_000 }).toBeGreaterThan(0);
  await expect(page.getByText("Появление в зоне").first()).toBeVisible();
});
