import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import type { Locale } from "../api/types";
import { BrandMark, Icon } from "../components/Icon";
import { useErrorText } from "../components/ui";
import { setLocale } from "../i18n";
import { useAuth } from "../lib/auth";
import { PRODUCT, uiMode } from "../lib/mode";

export function LoginPage() {
  const { t, i18n } = useTranslation();
  const { login } = useAuth();
  const errText = useErrorText();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const mode = uiMode();
  const cases = mode === "both" ? (["yellow", "parking"] as const) : ([mode] as const);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username.trim(), password, i18n.language as Locale);
    } catch (err) {
      setError(errText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-page">
      <section className={`login-hero ${mode === "parking" ? "parking" : ""}`}>
        <div className="row" style={{ gap: 12 }}>
          <BrandMark module={mode} />
          <div>
            <div style={{ fontWeight: 700 }}>{mode === "both" ? t("app.name") : PRODUCT[mode]}</div>
            <div style={{ color: "#9fb2cc", fontSize: 12.5 }}>{t("app.region")}</div>
          </div>
        </div>
        <div style={{ position: "relative", zIndex: 1 }}>
          <h1>{mode === "both" ? t("app.tagline") : t(`product.${mode}.title`)}</h1>
          <p>{mode === "both" ? t("login.subtitle") : t(`login.hero_${mode}`)}</p>
          <div className="login-cases">
            {cases.map((m) => (
              <div className="login-case" key={m}>
                <strong>{PRODUCT[m]}</strong>
                <ul>
                  {(t(`login.points_${m}`, { returnObjects: true }) as string[]).map((x) => (
                    <li key={x}>{x}</li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </div>
        <div className="line" aria-hidden />
        <div style={{ color: "#7f93b0", fontSize: 12, position: "relative", zIndex: 1 }}>ГУ «Управление цифровых технологий области Ұлытау» · Ulytau Hub</div>
      </section>
      <section className="login-form-wrap">
        <form className="login-form card card-body" onSubmit={submit}>
          <div className="login-mobile-brand">
            <BrandMark module={mode} />
            <div>
              <div style={{ fontWeight: 700 }}>{mode === "both" ? t("app.name") : PRODUCT[mode]}</div>
              <div className="small faint">{t("app.region")}</div>
            </div>
          </div>
          <div>
            <h2 style={{ fontSize: 20 }}>{t("login.title")}</h2>
          </div>
          <div className="field">
            <span>{t("login.language")}</span>
            <div className="seg" role="group">
              {(["kk", "ru"] as Locale[]).map((l) => (
                <button key={l} type="button" aria-pressed={i18n.language === l} onClick={() => setLocale(l)}>
                  {l === "kk" ? "Қазақша" : "Русский"}
                </button>
              ))}
            </div>
          </div>
          <label className="field">
            <span>{t("login.username")}</span>
            <input className="input" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required autoFocus />
          </label>
          <label className="field">
            <span>{t("login.password")}</span>
            <input className="input" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
          </label>
          {error && (
            <div className="banner banner-error" role="alert">
              <Icon name="alert" />
              {error}
            </div>
          )}
          <button className="btn btn-primary" type="submit" disabled={busy || !username || !password}>
            {busy ? <span className="spinner" /> : null}
            {t("login.submit")}
          </button>
        </form>
      </section>
    </div>
  );
}
