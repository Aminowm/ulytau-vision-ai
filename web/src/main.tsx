import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter } from "react-router-dom";
import "./i18n";
import "./styles/app.css";
import { App } from "./App";
import { AuthProvider } from "./lib/auth";
import { ApiError } from "./api/client";
import { storedTheme, uiMode } from "./lib/mode";

// Тема и модуль экземпляра — до первого рендера, чтобы не было вспышки другой темы
document.documentElement.dataset.theme = storedTheme();
document.title = uiMode() === "yellow" ? "Yellow Line Guard · Ulytau Vision" : uiMode() === "parking" ? "Smart Parking · Ulytau Vision" : document.title;

const qc = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      retry: (n, e) => !(e instanceof ApiError && e.status < 500) && n < 2,
      refetchOnWindowFocus: true,
    },
  },
});

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={qc}>
      <BrowserRouter>
        <AuthProvider>
          <App />
        </AuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>,
);
