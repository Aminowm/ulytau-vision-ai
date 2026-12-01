import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, setCsrf, setOnUnauthorized } from "../api/client";
import type { Locale, Role, User } from "../api/types";
import { setLocale } from "../i18n";
import { moduleOn } from "./mode";

interface AuthState {
  user: User | null;
  ready: boolean;
  login: (username: string, password: string, locale: Locale) => Promise<User>;
  logout: () => Promise<void>;
  changeLocale: (l: Locale) => void;
  can: (...roles: Role[]) => boolean;
}

const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(false);
  const qc = useQueryClient();

  useEffect(() => {
    setOnUnauthorized(() => {
      setUser(null);
      qc.clear();
    });
    api<{ user: User; csrf_token: string }>("/auth/me")
      .then((r) => {
        setCsrf(r.csrf_token);
        setUser(r.user);
        setLocale(r.user.locale);
      })
      .catch(() => setUser(null))
      .finally(() => setReady(true));
  }, [qc]);

  const login = useCallback(async (username: string, password: string, locale: Locale) => {
    const r = await api<{ user: User; csrf_token: string }>("/auth/login", {
      method: "POST",
      body: { username, password, locale },
    });
    setCsrf(r.csrf_token);
    setUser(r.user);
    setLocale(r.user.locale);
    return r.user;
  }, []);

  const logout = useCallback(async () => {
    try {
      await api("/auth/logout", { method: "POST" });
    } finally {
      setUser(null);
      qc.clear();
    }
  }, [qc]);

  const changeLocale = useCallback(
    (l: Locale) => {
      setLocale(l);
      if (user) {
        setUser({ ...user, locale: l });
        void api("/auth/me/locale", { method: "PUT", body: { locale: l } }).catch(() => undefined);
      }
    },
    [user],
  );

  const can = useCallback((...roles: Role[]) => !!user && roles.includes(user.role), [user]);

  return <Ctx.Provider value={{ user, ready, login, logout, changeLocale, can }}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthState {
  const v = useContext(Ctx);
  if (!v) throw new Error("AuthProvider missing");
  return v;
}

export function homeFor(role: Role): string {
  // Сотрудник по штрафам работает только с Y, получатель — только с P; на стенде другого кейса — монитор нет,
  // поэтому им показывается их раздел, если он включён, иначе страница «нет доступа на этом стенде».
  const home = { admin: "/", operator: "/", inspector: "/yellow/queue", recipient: "/cabinet", presenter: "/demo" }[role];
  if (role === "inspector" && !moduleOn("yellow")) return "/no-access";
  if (role === "recipient" && !moduleOn("parking")) return "/no-access";
  return home;
}
