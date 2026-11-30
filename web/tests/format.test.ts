import i18n from "../src/i18n";
import { fmtDateTime, fmtDuration, fmtKzt, normalizePlate } from "../src/lib/format";

describe("форматирование", () => {
  it("время в Asia/Almaty (UTC+5), ДД.ММ.ГГГГ ЧЧ:ММ:СС", () => {
    expect(fmtDateTime("2026-11-28T04:00:05.000Z")).toBe("28.11.2026 09:00:05");
    expect(fmtDateTime(null)).toBe("—");
  });
  it("длительности как в PDF", async () => {
    await i18n.changeLanguage("ru");
    const t = i18n.t.bind(i18n);
    expect(fmtDuration(76 * 60_000, t)).toBe("1 ч 16 мин");
    expect(fmtDuration(60 * 60_000, t)).toBe("1 ч 0 мин");
    expect(fmtDuration(15 * 60_000, t)).toBe("15 мин");
    expect(fmtDuration(42_000, t)).toBe("42 с");
    expect(fmtDuration(75 * 60_000 + 30_000, t)).toBe("1 ч 15 мин 30 с");
    expect(fmtDuration(16 * 60_000 + 26_000, t)).toBe("16 мин 26 с");
    expect(fmtDuration(0, t)).toBe("0 с");
    await i18n.changeLanguage("kk");
    expect(fmtDuration(76 * 60_000, i18n.t.bind(i18n))).toBe("1 сағ 16 мин");
  });
  it("суммы в тенге", () => {
    expect(fmtKzt(200).replace(/\s/g, " ")).toBe("200 ₸");
    expect(fmtKzt(null)).toBe("—");
  });
  it("нормализация номера как на сервере", () => {
    expect(normalizePlate("777 кza 02")).toBe("777KZA02");
    expect(normalizePlate("123-abc-20")).toBe("123ABC20");
  });
});
