import { lineToPolygon } from "../src/lib/geometry";

describe("lineToPolygon (совпадает с api/app/geometry.py)", () => {
  it("полоса слева от горизонтальной линии лежит выше неё (ось y вниз)", () => {
    const poly = lineToPolygon([[0.1, 0.8], [0.9, 0.8]], 0.05, "left", 16 / 9);
    const ys = poly.map((p) => p[1]).sort();
    expect(poly).toHaveLength(4);
    expect(ys[0]).toBeCloseTo(0.75);
    expect(ys[3]).toBeCloseTo(0.8);
  });
  it("справа — ниже линии; обе стороны — симметрично", () => {
    const r = lineToPolygon([[0.1, 0.5], [0.9, 0.5]], 0.1, "right", 1);
    expect(Math.max(...r.map((p) => p[1]))).toBeCloseTo(0.6);
    const b = lineToPolygon([[0.1, 0.5], [0.9, 0.5]], 0.1, "both", 1);
    expect(Math.min(...b.map((p) => p[1]))).toBeCloseTo(0.45);
    expect(Math.max(...b.map((p) => p[1]))).toBeCloseTo(0.55);
  });
  it("полоса обрезается рамкой кадра", () => {
    const poly = lineToPolygon([[0.1, 0.02], [0.9, 0.02]], 0.1, "left", 1);
    expect(Math.min(...poly.map((p) => p[1]))).toBe(0);
  });
  it("меньше двух точек — пусто", () => {
    expect(lineToPolygon([[0.1, 0.1]], 0.1, "left", 1)).toEqual([]);
  });
});
