import ru from "../src/i18n/ru.json";
import kk from "../src/i18n/kk.json";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

type Tree = { [k: string]: string | string[] | Tree };
function keys(o: Tree, prefix = ""): string[] {
  return Object.entries(o).flatMap(([k, v]) =>
    typeof v === "object" && !Array.isArray(v) ? keys(v as Tree, `${prefix}${k}.`) : [`${prefix}${k}`],
  );
}
function get(o: Tree, path: string): unknown {
  return path.split(".").reduce<unknown>((acc, k) => (acc as Tree | undefined)?.[k], o);
}
function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? walk(p) : /\.tsx?$/.test(f) ? [p] : [];
  });
}

describe("локализация kk/ru", () => {
  it("одинаковый набор ключей", () => {
    expect(keys(kk as Tree).sort()).toEqual(keys(ru as Tree).sort());
  });
  it("нет пустых переводов, плейсхолдеры совпадают", () => {
    for (const k of keys(ru as Tree)) {
      const a = String(get(ru as Tree, k));
      const b = String(get(kk as Tree, k));
      expect(b.length, k).toBeGreaterThan(0);
      const ph = (s: string) => (s.match(/\{\{\w+\}\}/g) ?? []).sort();
      expect(ph(b), k).toEqual(ph(a));
    }
  });
  it("казахский словарь содержит специфичные буквы (не копия русского)", () => {
    expect(JSON.stringify(kk)).toMatch(/[әғқңөұүһі]/);
  });
  it("все статические ключи t('…') из кода существуют в словаре", () => {
    const missing: string[] = [];
    for (const file of walk(join(__dirname, "../src"))) {
      const src = readFileSync(file, "utf8");
      for (const m of src.matchAll(/\bt\("([a-z_]+(?:\.[a-z0-9_]+)+)"/g)) {
        if (get(ru as Tree, m[1]) === undefined) missing.push(`${file}: ${m[1]}`);
      }
    }
    expect(missing).toEqual([]);
  });
  it("коды ошибок API имеют перевод", () => {
    const codes = ["unauthorized", "forbidden", "csrf", "bad_credentials", "zone_overlap", "version_conflict", "too_many_attempts", "zone_geometry"];
    for (const c of codes) expect(get(ru as Tree, `errors.${c}`), c).toBeTruthy();
  });
});
