// Набор линейных иконок (собственные SVG-пути, без внешних зависимостей).
const P: Record<string, string> = {
  monitor: "M3 4h18v12H3zM8 20h8M12 16v4",
  alert: "M12 3 2 20h20L12 3zm0 6v5m0 3v.5",
  list: "M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01",
  car: "M5 16h14M6 16l1.5-5h9L18 16M7 16v2m10-2v2M4 16h16v-2.5a2 2 0 0 0-1-1.7M7.5 13.5h.01M16.5 13.5h.01",
  inbox: "M4 13h4l2 3h4l2-3h4M4 13l2-8h12l2 8v6H4z",
  chart: "M4 20V10m6 10V4m6 16v-7m4 7H2",
  parking: "M6 21V3h7a5 5 0 0 1 0 10H6",
  scan: "M4 8V5a1 1 0 0 1 1-1h3m8 0h3a1 1 0 0 1 1 1v3m0 8v3a1 1 0 0 1-1 1h-3m-8 0H5a1 1 0 0 1-1-1v-3M7 12h10",
  send: "M22 2 11 13M22 2l-7 20-4-9-9-4z",
  camera: "M3 7h4l2-3h6l2 3h4v13H3zM12 17a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
  sliders: "M4 21v-7m0-4V3m8 18v-9m0-4V3m8 18v-5m0-4V3M1 14h6m2-6h6m2 8h6",
  users: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zm13 10v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8",
  mail: "M3 5h18v14H3zM3 6l9 7 9-7",
  logout: "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4m7 14 5-5-5-5m5 5H9",
  clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zm0-14v5l3 2",
  check: "M20 6 9 17l-5-5",
  flag: "M4 22V4m0 0h13l-2 4 2 4H4",
  question: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3m.1 4h.01",
  bang: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zm0-13v5m0 3.5v.5",
  download: "M12 3v12m0 0-4-4m4 4 4-4M4 17v3h16v-3",
  search: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zm10 2-4.3-4.3",
  plus: "M12 5v14M5 12h14",
  trash: "M3 6h18M8 6V4h8v2m-9 0 1 14h8l1-14",
  edit: "M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4",
  refresh: "M21 12a9 9 0 1 1-3-6.7L21 8M21 3v5h-5",
  menu: "M3 6h18M3 12h18M3 18h18",
  arrowLeft: "M19 12H5m6-6-6 6 6 6",
  upload: "M12 21V9m0 0-4 4m4-4 4 4M4 7V4h16v3",
  undo: "M9 14 4 9l5-5M4 9h11a5 5 0 0 1 0 10h-3",
  pin: "M12 21s7-6.2 7-12a7 7 0 1 0-14 0c0 5.8 7 12 7 12zm0-9a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  info: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zm0-10v6m0-9.5V8",
  test: "M9 3h6M10 3v6L4 19a1.5 1.5 0 0 0 1.3 2h13.4A1.5 1.5 0 0 0 20 19l-6-10V3",
  wallet: "M3 7h18v13H3zM3 7l3-4h12l3 4M16 14h.01",
  x: "M18 6 6 18M6 6l12 12",
  sun: "M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 1v2m0 18v2M4.2 4.2l1.4 1.4m12.8 12.8 1.4 1.4M1 12h2m18 0h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4",
  moon: "M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z",
  eye: "M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12zm11 3a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  layers: "m12 2 10 5-10 5L2 7l10-5zM2 17l10 5 10-5M2 12l10 5 10-5",
  video: "M15 10l6-4v12l-6-4M3 6h12v12H3z",
  play: "M7 4l13 8-13 8z",
  stop: "M6 6h12v12H6z",
  presenter: "M4 4h16v11H4zM12 15v5M8 20h8M10 8l4 2.5-4 2.5z",
  expand: "M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7",
  cpu: "M6 6h12v12H6zM9 9h6v6H9zM9 2v4m6-4v4M9 18v4m6-4v4M2 9h4m-4 6h4m12-6h4m-4 6h4",
};

export function Icon({ name, size, title }: { name: keyof typeof P | string; size?: number; title?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden={title ? undefined : true}
      role={title ? "img" : undefined}
    >
      {title && <title>{title}</title>}
      <path d={P[name] ?? P.info} />
    </svg>
  );
}

export function BrandMark({ module }: { module?: "yellow" | "parking" | "both" }) {
  // Y — жёлтая линия под объективом, P — знак парковки; общий — оба элемента.
  return (
    <svg className="brand-mark" viewBox="0 0 32 32" aria-hidden>
      <rect width="32" height="32" rx="8" fill="#16365f" />
      {module !== "parking" && <path d="M5 25h22" stroke="#f2b705" strokeWidth="3" strokeLinecap="round" />}
      <circle cx="16" cy="13.5" r="7" fill="none" stroke="#e8eef7" strokeWidth="2" />
      <circle cx="16" cy="13.5" r="3" fill={module === "yellow" ? "#f2b705" : "#5b9bff"} />
      {module === "parking" && <path d="M12 26v-5h3a1.6 1.6 0 0 1 0 3.2h-3" fill="none" stroke="#5b9bff" strokeWidth="2" strokeLinecap="round" />}
    </svg>
  );
}
