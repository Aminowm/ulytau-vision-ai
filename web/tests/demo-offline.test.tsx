// Публичная защита: спикер потерял интернет (браузер офлайн) — панель показа обязана показать «Нет связи»,
// а не застывшее «Связь с сервером есть» (TanStack Query по умолчанию ставит запросы на паузу без ошибки).
import { onlineManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { I18nextProvider } from "react-i18next";
import i18n from "../src/i18n";
import { DemoPage } from "../src/pages/Demo";
vi.mock("../src/lib/auth", () => ({ useAuth: () => ({ can: () => false }) }));   // страница без входа: блок загрузки скрыт

const state = {
  module: "yellow", mail: "blocked",
  scenarios: [{ id: "y-video", kind: "video", camera: "cam-y-demo", title: { ru: "Запись", kk: "Жазба" }, note: { ru: "", kk: "" },
                camera_status: null, fps: null, last_seen_at: null, duration_ms: 15000, position_ms: null, stream: null }],
  state: { phase: "idle", scenario: null, started_at: null, by: null, error: null, busy_camera: null },
};

afterEach(() => { onlineManager.setOnline(true); vi.unstubAllGlobals(); });

it("браузер офлайн → баннер «Нет связи с сервером», после возврата сети — «Связь восстановлена»", async () => {
  await i18n.changeLanguage("ru");
  let offline = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (offline) throw new TypeError("Failed to fetch");
    const body = String(url).includes("/demo") ? state : { id: "cam-y-demo", name: "ДЕМО", status: "offline" };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  const qc = new QueryClient();
  render(<QueryClientProvider client={qc}><I18nextProvider i18n={i18n}><DemoPage /></I18nextProvider></QueryClientProvider>);
  expect(await screen.findByText(/Связь с сервером есть/)).toBeInTheDocument();
  offline = true;
  onlineManager.setOnline(false);
  expect(await screen.findByText(/Нет связи с сервером/, {}, { timeout: 5000 })).toBeInTheDocument();
  offline = false;
  onlineManager.setOnline(true);
  expect(await screen.findByText(/Связь восстановлена/, {}, { timeout: 5000 })).toBeInTheDocument();
}, 15000);
