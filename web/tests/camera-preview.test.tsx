import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { I18nextProvider } from "react-i18next";
import i18n from "../src/i18n";
import { api } from "../src/api/client";
import { CameraPreview } from "../src/components/CameraPreview";
import type { Camera } from "../src/api/types";

vi.mock("../src/api/client", () => ({api: vi.fn()}));
const cam: Camera = {id:"cam-y", name:"Y", module:"yellow", address:"", lat:null, lon:null,
  is_active:true, status:"offline", health:null, last_seen_at:null, zones_count:1};
async function show() {
  await i18n.changeLanguage("ru");
  const client = new QueryClient({defaultOptions:{queries:{retry:false}}});
  return render(<QueryClientProvider client={client}><I18nextProvider i18n={i18n}>
    <CameraPreview cam={cam}/></I18nextProvider></QueryClientProvider>);
}
afterEach(() => {vi.resetAllMocks(); vi.unstubAllGlobals();});

it("сигнал потерян: не показывает старую рамку или кнопку воспроизведения", async () => {
  vi.mocked(api).mockResolvedValue({run:"a", source:"live", status:"no_signal", frames:[]});
  const page = await show();
  expect(await screen.findByText("Нет видеосигнала")).toBeVisible();
  expect(page.container.querySelector(".cv-box")).toBeNull();
  expect(screen.queryByRole("slider")).toBeNull();
});

it("запись с пропавшим треком: показывает только полученные ID, геометрию и показатели", async () => {
  vi.stubGlobal("Image", class { src = ""; async decode() {} });
  vi.mocked(api).mockImplementation(async path => path.endsWith("/preview")
    ? {run:"a", source:"file", status:"complete", frames:[600]}
    : {run:"a", source:"file", ms:600, captured_at:"2026-01-01T00:00:00Z", width:100, height:50,
       jpeg:"test", zones:[], lost:[11], tracks:[{track_id:9,bbox:[.1,.1,.5,.5],score:.94,class_id:2,
       plate:null,plates:[],ocr_confidence:null,visits:[{zone_id:"z",status:"in_zone",still_ms:600}]}]});
  const page = await show();
  expect(await screen.findByRole("slider")).toBeVisible();
  expect(screen.getByText(/Воспроизведение записи/)).toBeVisible();
  expect(screen.getByText(/Потерян трек.*#11/)).toBeVisible();
  expect(screen.getByText(/YOLOX 94%/)).toBeVisible();
  expect(page.container.querySelectorAll(".cv-box")).toHaveLength(1);
  expect(page.container.querySelector(".cv-plate")).toBeNull();
  expect(screen.queryByText(/OCR \d/)).toBeNull();
});

it("архивная запись: название зоны вместо ID и статус обработки вместо «нет связи»", async () => {
  vi.stubGlobal("Image", class { src = ""; async decode() {} });
  vi.mocked(api).mockImplementation(async path => path.endsWith("/zones")
    ? {items:[{id:"zn_3857c6943c", name:"Зона у остановки"}]}
    : path.endsWith("/preview")
    ? {run:"a", source:"file", status:"complete", frames:[600]}
    : {run:"a", source:"file", ms:600, captured_at:"2026-01-01T00:00:00Z", width:100, height:50,
       jpeg:"test", zones:[], lost:[], tracks:[{track_id:9,bbox:[.1,.1,.5,.5],score:.94,class_id:2,
       plate:null,plates:[],ocr_confidence:null,visits:[{zone_id:"zn_3857c6943c",status:"in_zone",still_ms:600}]}]});
  await show();
  expect(await screen.findByText(/В зоне · Зона у остановки/)).toBeVisible();
  expect(screen.queryByText(/zn_3857c6943c/)).toBeNull();
  expect(screen.getByTestId("source-status")).toHaveTextContent("Запись обработана");
  expect(screen.queryByText("нет связи")).toBeNull();
});

it("поток камеры без связи: статус камеры сохраняется", async () => {
  vi.mocked(api).mockImplementation(async path => path.endsWith("/zones") ? {items:[]}
    : {run:null, source:null, status:"no_signal", frames:[]});
  await show();
  expect(await screen.findByTestId("source-status")).toHaveTextContent("нет связи");
});
