// M3: режим экземпляра и разметка AI только по фактическим данным события CV.
import { fireEvent, render, screen } from "@testing-library/react";
import { I18nextProvider } from "react-i18next";
import i18n from "../src/i18n";
import type { EvidenceItem } from "../src/api/types";
import { EvidenceViewer } from "../src/components/Frame";
import { _setMode, enabledModules, moduleOn, readMode } from "../src/lib/mode";

const wrap = (ui: React.ReactNode) => render(<I18nextProvider i18n={i18n}>{ui}</I18nextProvider>);

const frame = (over: Partial<EvidenceItem> = {}): EvidenceItem => ({
  id: "f1",
  kind: "frame",
  captured_at: "2026-11-28T04:02:00Z",
  event_type: "yellow.detected",
  integrity: "ok",
  url: "/api/v1/evidence/f1",
  synthetic: false,
  annotation: {
    event_id: "evt_1",
    event_type: "yellow.detected",
    same_frame: true,
    zone: { id: "z1", version: 2, polygon: [[0.1, 0.5], [0.9, 0.5], [0.9, 0.9]] },
    vehicle: { bbox: [0.4, 0.5, 0.6, 0.8], track_id: 7 },
    plate: { status: "read", text: "123ABC02", confidence: 0.91 },
  },
  ...over,
});

describe("режим экземпляра", () => {
  afterEach(() => _setMode(null));
  it("читается из метатега, по умолчанию — оба кейса", () => {
    const doc = document.implementation.createHTMLDocument("");
    expect(readMode(doc)).toBe("both");
    const m = doc.createElement("meta");
    m.name = "uv-module";
    m.content = "parking";
    doc.head.appendChild(m);
    expect(readMode(doc)).toBe("parking");
    m.content = "bogus";
    expect(readMode(doc)).toBe("both");
  });
  it("стенд одного кейса отключает другой", () => {
    _setMode("yellow");
    expect(moduleOn("yellow")).toBe(true);
    expect(moduleOn("parking")).toBe(false);
    expect(enabledModules()).toEqual(["yellow"]);
  });
});

describe("разметка AI на кадре", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("ru");
  });
  it("рамка ТС, трек и OCR из события того же кадра; рамки номера нет", () => {
    const { container } = wrap(<EvidenceViewer items={[frame()]} module="yellow" labelFor={() => "Момент обнаружения"} />);
    const rect = container.querySelector('[data-testid="ai-vehicle"]')!;
    expect(rect.getAttribute("x")).toBe("0.4");
    expect(Number(rect.getAttribute("width"))).toBeCloseTo(0.2);
    expect(screen.getByText(/ТС\s*#7/)).toBeInTheDocument();
    expect(screen.getByText("123ABC02")).toBeInTheDocument();
    expect(screen.getByText("OCR 91%")).toBeInTheDocument();
    expect(container.querySelectorAll("svg.ai rect")).toHaveLength(1); // только ТС, рамку номера контракт не передаёт
    expect(screen.getByText(/контракт CV v1 не передаёт/)).toBeInTheDocument();
  });
  it("переиспользованный кадр: только зона, без рамки и без OCR", () => {
    const f = frame();
    f.annotation = { ...f.annotation!, same_frame: false, vehicle: null, plate: null };
    const { container } = wrap(<EvidenceViewer items={[f]} module="yellow" labelFor={() => "Кадр"} />);
    expect(container.querySelector('[data-testid="ai-vehicle"]')).toBeNull();
    expect(container.querySelector("svg.ai polygon")).not.toBeNull();
    expect(screen.getByText(/рамка ТС для этого кадра не передавалась/)).toBeInTheDocument();
  });
  it("без события CV разметка не рисуется", () => {
    const { container } = wrap(<EvidenceViewer items={[frame({ annotation: null })]} module="parking" labelFor={() => "Кадр въезда"} />);
    expect(container.querySelector('[data-testid="ai-overlay"]')).toBeNull();
    expect(screen.getByText("Для этого кадра нет события CV с разметкой.")).toBeInTheDocument();
  });
  it("разметку можно скрыть, кадр остаётся", () => {
    const { container } = wrap(<EvidenceViewer items={[frame()]} module="yellow" labelFor={() => "Кадр"} />);
    fireEvent.click(screen.getByRole("button", { name: /Разметка AI/ }));
    expect(container.querySelector('[data-testid="ai-overlay"]')).toBeNull();
    expect(container.querySelector(".frame img")).not.toBeNull();
  });
  it("казахские подписи разметки", async () => {
    await i18n.changeLanguage("kk");
    wrap(<EvidenceViewer items={[frame()]} module="yellow" labelFor={() => "Кадр"} />);
    expect(screen.getByText(/КҚ\s*#7/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /ЖИ белгілеуі/ })).toBeInTheDocument();
  });
});
