import type { ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import type { Module, Role } from "./api/types";
import { Layout } from "./components/Layout";
import { Empty, Loading } from "./components/ui";
import { useTranslation } from "react-i18next";
import { homeFor, useAuth } from "./lib/auth";
import { moduleOn } from "./lib/mode";
import { LoginPage } from "./pages/Login";
import { MonitorPage } from "./pages/Monitor";
import { ViolationsPage } from "./pages/yellow/Violations";
import { VisitsPage } from "./pages/yellow/Visits";
import { ViolationCardPage } from "./pages/yellow/ViolationCard";
import { YellowAnalyticsPage } from "./pages/yellow/Analytics";
import { SessionsPage } from "./pages/parking/Sessions";
import { SessionDetailPage } from "./pages/parking/SessionDetail";
import { ParkingAnalyticsPage } from "./pages/parking/Analytics";
import { CabinetPage, CabinetRecordPage } from "./pages/parking/Cabinet";
import { RecognitionsPage } from "./pages/Recognitions";
import { DeliveriesPage } from "./pages/Deliveries";
import { CamerasPage } from "./pages/admin/Cameras";
import { ZoneEditorPage } from "./pages/admin/ZoneEditor";
import { SettingsPage } from "./pages/admin/Settings";
import { RecipientsPage } from "./pages/admin/Recipients";
import { UsersPage } from "./pages/admin/Users";
import { DemoPage } from "./pages/Demo";
import { BroadcastPage } from "./pages/Broadcast";
import { ConnectPage } from "./pages/Connect";

function Guard({ roles, module, children }: { roles: Role[]; module?: Module; children: ReactNode }) {
  const { user } = useAuth();
  if (!user) return null;
  // Отдельный стенд одного кейса не показывает разделы другого (UV_UI_MODULE)
  if (!roles.includes(user.role) || (module && !moduleOn(module))) return <Navigate to={homeFor(user.role)} replace />;
  return <>{children}</>;
}

function NoAccessPage() {
  const { t } = useTranslation();
  return (
    <div className="card">
      <Empty icon="info" title={t("mode.no_access_title")} hint={t("mode.no_access_hint")} />
    </div>
  );
}

const OPS: Role[] = ["admin", "operator", "presenter"];
const Y_VIEW: Role[] = ["admin", "operator", "inspector", "presenter"];

export function App() {
  const { user, ready } = useAuth();
  const loc = useLocation();
  if (loc.pathname === "/broadcast") return <BroadcastPage />;   // доступ по токену ссылки, без входа
  if (!ready) return <Loading />;
  if (!user) {
    if (loc.pathname !== "/login") return <Navigate to="/login" replace state={{ from: loc.pathname + loc.search }} />;
    return <LoginPage />;
  }
  return (
    <Routes>
      <Route path="/login" element={<Navigate to={(loc.state as { from?: string })?.from ?? homeFor(user.role)} replace />} />
      <Route element={<Layout />}>
        <Route index element={<Guard roles={OPS}><MonitorPage /></Guard>} />
        <Route path="yellow/violations" element={<Guard roles={Y_VIEW} module="yellow"><ViolationsPage /></Guard>} />
        <Route path="yellow/queue" element={<Guard roles={["admin", "inspector"]} module="yellow"><ViolationsPage queue /></Guard>} />
        <Route path="yellow/violations/:id" element={<Guard roles={Y_VIEW} module="yellow"><ViolationCardPage /></Guard>} />
        <Route path="yellow/visits" element={<Guard roles={OPS} module="yellow"><VisitsPage /></Guard>} />
        <Route path="yellow/analytics" element={<Guard roles={OPS} module="yellow"><YellowAnalyticsPage /></Guard>} />
        <Route path="parking/sessions" element={<Guard roles={OPS} module="parking"><SessionsPage /></Guard>} />
        <Route path="parking/sessions/:id" element={<Guard roles={OPS} module="parking"><SessionDetailPage /></Guard>} />
        <Route path="parking/analytics" element={<Guard roles={OPS} module="parking"><ParkingAnalyticsPage /></Guard>} />
        <Route path="cabinet" element={<Guard roles={["recipient"]} module="parking"><CabinetPage /></Guard>} />
        <Route path="cabinet/:id" element={<Guard roles={["recipient"]} module="parking"><CabinetRecordPage /></Guard>} />
        <Route path="recognitions" element={<Guard roles={OPS}><RecognitionsPage /></Guard>} />
        <Route path="deliveries" element={<Guard roles={OPS}><DeliveriesPage /></Guard>} />
        <Route path="admin/cameras" element={<Guard roles={["admin"]}><CamerasPage /></Guard>} />
        <Route path="admin/cameras/:id/zones" element={<Guard roles={["admin"]}><ZoneEditorPage /></Guard>} />
        <Route path="admin/settings" element={<Guard roles={["admin"]}><SettingsPage /></Guard>} />
        <Route path="admin/recipients" element={<Guard roles={["admin"]}><RecipientsPage /></Guard>} />
        <Route path="admin/users" element={<Guard roles={["admin"]}><UsersPage /></Guard>} />
        <Route path="connect" element={<Guard roles={["admin"]}><ConnectPage /></Guard>} />
        <Route path="demo" element={<Guard roles={["admin", "presenter"]}><DemoPage /></Guard>} />
        <Route path="no-access" element={<NoAccessPage />} />
        <Route path="*" element={<Navigate to={homeFor(user.role)} replace />} />
      </Route>
    </Routes>
  );
}
