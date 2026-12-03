// Типы ответов /api/v1 (соответствуют api/app/serialize.py).
export type Role = "admin" | "operator" | "inspector" | "recipient" | "presenter";
export type Locale = "ru" | "kk";
export type Module = "yellow" | "parking";
export type PlateStatus = "read" | "unreadable" | "pending";
export type ViolationStatus = "detected" | "resolved" | "fixed";
export type VisitStatus = "in_zone" | "passed" | ViolationStatus;
export type DeliveryStatus = "pending" | "sent" | "failed" | "none";

export interface User {
  id: number;
  username: string;
  role: Role;
  display_name: string;
  email: string | null;
  locale: Locale;
  is_active: boolean;
}

export interface Plate {
  status: PlateStatus;
  text: string | null;
  raw?: string | null;
  confidence?: number | null;
  votes?: number | null;
}

export interface Camera {
  id: string;
  demo?: boolean;
  module: Module;
  name: string;
  city?: string;
  address: string;
  lat: number | null;
  lon: number | null;
  is_active: boolean;
  status: "online" | "degraded" | "offline" | "unknown";
  last_seen_at: string | null;
  health: Record<string, unknown> | null;
  zones_count: number | null;
}

export type Pt = [number, number];

export interface Zone {
  id: string;
  camera_id: string;
  module: Module;
  name: string;
  address: string;
  kind: "line" | "polygon";
  points: Pt[];
  line_width: number | null;
  line_side: "left" | "right" | "both" | null;
  frame_aspect: number;
  polygon: Pt[];
  version: number;
  is_active: boolean;
  updated_at: string;
}

export interface Ref {
  id: string;
  name: string;
  address?: string;
  version?: number;
}

/** Что AI видел на кадре — из принятого события CV (api/app/services/evidence.py: annotations). */
export interface FrameAnnotation {
  event_id: string;
  event_type: string;
  /** true — событие и кадр из одного сэмпла (время совпадает), рамке и OCR можно верить для этого кадра */
  same_frame: boolean;
  zone: { id: string; version: number; polygon: Pt[] } | null;
  vehicle: { bbox: [number, number, number, number]; track_id: number | null } | null;
  plate: { status: PlateStatus; text: string | null; confidence: number | null } | null;
}

export interface EvidenceItem {
  id: string;
  kind: "frame" | "plate_crop";
  captured_at: string | null;
  event_type: string | null;
  integrity: "ok" | "missing" | "hash_mismatch" | "purged";
  url: string;
  synthetic: boolean;
  annotation?: FrameAnnotation | null;
}

export interface Violation {
  id: number;
  visit_id: string;
  status: ViolationStatus;
  camera: Ref;
  zone: Ref;
  plate: Plate;
  still_since: string | null;
  threshold_s: number | null;
  fix_window_s: number | null;
  detected_at: string;
  resolved_at: string | null;
  fixed_at: string | null;
  evidence_complete: boolean;
  review_status: "confirmed" | "rejected" | null;
  review_comment: string | null;
  reviewed_at: string | null;
  synthetic: boolean;
}

export interface Visit {
  id: string;
  status: VisitStatus;
  camera: Ref;
  zone: Ref;
  plate: Plate;
  entered_at: string | null;
  left_at: string | null;
  duration_ms: number | null;
  needs_review: boolean;
  review_reason: string | null;
  source_kind: string;
  synthetic: boolean;
}

export interface Delivery {
  id: number;
  event_id: string;
  module: Module;
  object_type: string;
  object_id: string;
  channel: string;
  recipient_id: number;
  address: string;
  status: Exclude<DeliveryStatus, "none">;
  attempts: number;
  last_error: string | null;
  created_at: string;
  sent_at: string | null;
  next_attempt_at: string | null;
  synthetic: boolean;
}

export interface TimelineStep {
  kind: "entered" | "still_since" | "detected" | "resolved" | "fixed" | "left";
  at: string;
  threshold_s?: number;
  fix_window_s?: number;
}

export interface ViolationDetail extends Violation {
  visit: Visit | null;
  timeline: TimelineStep[];
  evidence: EvidenceItem[];
  deliveries: Delivery[];
  zone_snapshot: { polygon: Pt[]; name: string; version: number } | null;
}

export interface ParkingSession {
  id: string;
  status: "open" | "closed" | "review";
  camera_id: string;
  zone: Ref;
  plate: Plate;
  entry_at: string | null;
  exit_at: string | null;
  duration_ms: number | null;
  real_duration_ms: number | null;
  paid_ms: number | null;
  amount_kzt: number | null;
  tariff: { free_ms: number; rate_kzt: number; version: number | null } | null;
  time_scale: number;
  needs_review: boolean;
  review_reason: string | null;
  delivery_status: DeliveryStatus | null;
  source_kind: string;
  synthetic: boolean;
}

export interface Calculation {
  duration_ms: number;
  free_ms: number;
  paid_ms: number;
  billable_hours: number;
  rate_kzt: number;
  amount_kzt: number;
  matches_stored: boolean;
  time_scale: number;
  real_duration_ms: number | null;
}

export interface ParkingDetail extends ParkingSession {
  calculation: Calculation | null;
  evidence: EvidenceItem[];
  deliveries?: Delivery[];
}

export interface FeedItem {
  id: number;
  created_at: string;
  observed_at: string;
  module: Module;
  kind: string;
  severity: "info" | "warn" | "alert";
  camera_id: string;
  object_type: string;
  object_id: string;
  plate: { status: PlateStatus | null; text: string | null };
  data: Record<string, unknown>;
  synthetic: boolean;
}

export interface Recognition {
  id: number;
  camera_id: string;
  module: Module;
  observed_at: string;
  track_id: number | null;
  visit_id: string | null;
  plate: Plate;
  frame_url: string | null;
  crop_url: string | null;
  synthetic: boolean;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
  total: number;
}

export interface Counts {
  total: number;
  detected: number;
  resolved: number;
  fixed: number;
}

export interface YellowAnalytics {
  period: { from: string | null; to: string | null; granularity: string; timezone: string };
  totals: Counts;
  resolved_share: { numerator: number; denominator: number; value: number | null };
  series: (Counts & { bucket: string })[];
  by_camera: (Counts & { camera_id: string; name: string })[];
  by_hour: (Counts & { hour: number })[];
  heatmap: number[][];
  repeat_offenders: { plate: string; count: number; last_at: string }[];
  repeat_offenders_count: number;
}

export interface ParkingAnalytics {
  period: { from: string | null; to: string | null; timezone: string };
  totals: {
    sessions: number;
    paid_sessions: number;
    free_sessions: number;
    amount_kzt: number;
    avg_duration_ms: number | null;
  };
  by_day: { day: string; sessions: number; amount_kzt: number }[];
  by_hour: { hour: number; avg_occupied: number }[];
}

export interface Occupancy {
  occupied: number;
  uncertain: number;
  capacity: number | null;
  free_estimate: number | null;
  estimate: boolean;
  at: string;
}

export interface SettingsResp<T> {
  value: T;
  version: number;
  updated_at: string;
}
export interface YellowSettings {
  threshold_s: number;
  fix_window_s: number;
}
export interface ParkingSettings {
  free_min: number;
  rate_kzt: number;
  time_scale: number;
  capacity: number | null;
}

export interface Recipient {
  id: number;
  name: string;
  module: Module;
  channel: "email";
  address: string;
  locale: Locale;
  user_id: number | null;
  is_active: boolean;
}
