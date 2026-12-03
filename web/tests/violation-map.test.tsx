import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { I18nextProvider } from "react-i18next";
import i18n from "../src/i18n";
import { api } from "../src/api/client";
import { ViolationMap } from "../src/components/ViolationMap";

vi.mock("../src/api/client", () => ({api: vi.fn()}));
const base = {module: "yellow", address: "", is_active: true, status: "offline", health: null, last_seen_at: null, zones_count: 1};
afterEach(() => vi.resetAllMocks());

it("ставит камеры с координатами на схему, размер — по числу нарушений; без координат — списком", async () => {
  vi.mocked(api).mockResolvedValue({items: [
    {...base, id: "t1", name: "Тест-1", lat: 47.9, lon: 67.5},
    {...base, id: "t2", name: "Тест-2", lat: 47.91, lon: 67.52},
    {...base, id: "t3", name: "Без координат", lat: null, lon: null},
  ]});
  await i18n.changeLanguage("ru");
  const client = new QueryClient({defaultOptions: {queries: {retry: false}}});
  const page = render(<QueryClientProvider client={client}><I18nextProvider i18n={i18n}>
    <ViolationMap rows={[{camera_id: "t1", name: "Тест-1", total: 9, fixed: 4, resolved: 5}]}/></I18nextProvider></QueryClientProvider>);
  expect(await screen.findByText(/Без координат \(не показаны на схеме\): Без координат/)).toBeVisible();
  const circles = page.container.querySelectorAll("circle");
  expect(circles).toHaveLength(2);
  expect(Number(circles[0].getAttribute("r"))).toBeGreaterThan(Number(circles[1].getAttribute("r")));
  expect(page.container.textContent).toContain("9");
});
