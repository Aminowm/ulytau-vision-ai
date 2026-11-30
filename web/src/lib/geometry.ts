// Предпросмотр полосы «линия + ширина» — тот же алгоритм, что api/app/geometry.py (сервер — источник правды).
import type { Pt } from "../api/types";

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));

export function lineToPolygon(points: Pt[], width: number, side: "left" | "right" | "both", aspect: number): Pt[] {
  if (points.length < 2 || width <= 0) return [];
  const pts = points.map(([x, y]) => [x * aspect, y] as Pt);
  const normals: Pt[] = [];
  for (let i = 0; i < pts.length - 1; i++) {
    const dx = pts[i + 1][0] - pts[i][0];
    const dy = pts[i + 1][1] - pts[i][1];
    const ln = Math.hypot(dx, dy);
    if (ln === 0) return [];
    normals.push([dy / ln, -dx / ln]);
  }
  const offset = (dist: number): Pt[] =>
    pts.map((p, i) => {
      let n: Pt;
      let scale = 1;
      if (i === 0) n = normals[0];
      else if (i === pts.length - 1) n = normals[normals.length - 1];
      else {
        const [ax, ay] = normals[i - 1];
        const [bx, by] = normals[i];
        const mx = ax + bx;
        const my = ay + by;
        const ml = Math.hypot(mx, my);
        if (ml < 1e-9) n = [ax, ay];
        else {
          n = [mx / ml, my / ml];
          scale = Math.min(1 / Math.max(n[0] * ax + n[1] * ay, 1e-6), 3);
        }
      }
      return [p[0] + n[0] * dist * scale, p[1] + n[1] * dist * scale];
    });
  let a: Pt[];
  let b: Pt[];
  if (side === "left") [a, b] = [pts, offset(width)];
  else if (side === "right") [a, b] = [pts, offset(-width)];
  else [a, b] = [offset(width / 2), offset(-width / 2)];
  return [...a, ...[...b].reverse()].map(([x, y]) => [clamp01(x / aspect), clamp01(y)]);
}

export function toPoints(poly: Pt[]): string {
  return poly.map((p) => `${p[0]},${p[1]}`).join(" ");
}
