import { render, screen } from "@testing-library/react";
import { I18nextProvider } from "react-i18next";
import i18n from "../src/i18n";
import { DeliveryBadge, PlateBadge, StatusBadge, TestBadge } from "../src/components/ui";

const wrap = (ui: React.ReactNode) => render(<I18nextProvider i18n={i18n}>{ui}</I18nextProvider>);

describe("бейджи статусов", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("ru");
  });
  it("статус = иконка + текст", () => {
    const { container } = wrap(<StatusBadge status="fixed" />);
    expect(screen.getByText("зафиксировано")).toBeInTheDocument();
    expect(container.querySelector("svg")).not.toBeNull();
  });
  it("нечитаемый номер показывается явно", () => {
    wrap(<PlateBadge plate={{ status: "unreadable", text: null }} />);
    expect(screen.getByText("номер не распознан")).toBeInTheDocument();
  });
  it("тестовые данные помечены", () => {
    wrap(<TestBadge show />);
    expect(screen.getByText("СИНТ/ТЕСТ")).toBeInTheDocument();
  });
  it("казахский интерфейс", async () => {
    await i18n.changeLanguage("kk");
    wrap(<><StatusBadge status="resolved" /><DeliveryBadge status="sent" /></>);
    expect(screen.getByText("жойылды")).toBeInTheDocument();
    expect(screen.getByText("жіберілді")).toBeInTheDocument();
  });
});

describe("доказательства", () => {
  it("кадр, удалённый по сроку хранения, не запрашивается и подписан", async () => {
    const { EvidenceGallery } = await import("../src/components/ui");
    await i18n.changeLanguage("ru");
    const { container } = wrap(
      <EvidenceGallery
        items={[{ id: "e1", kind: "frame", captured_at: null, event_type: "visit.entered", integrity: "purged", url: "/api/v1/evidence/e1", synthetic: false }]}
        labelFor={() => "Появление"}
      />,
    );
    expect(screen.getByText("Кадр удалён по сроку хранения")).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });
});
