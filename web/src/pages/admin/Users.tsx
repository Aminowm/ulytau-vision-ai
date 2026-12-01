import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../../api/client";
import type { Locale, Role, User } from "../../api/types";
import { Icon } from "../../components/Icon";
import { ErrorBox, Loading, PageHead, useErrorText } from "../../components/ui";

interface Form { id?: number; username: string; password: string; role: Role; display_name: string; email: string; locale: Locale; is_active: boolean }
const ROLES: Role[] = ["admin", "operator", "inspector", "recipient", "presenter"];
const blank: Form = { username: "", password: "", role: "operator", display_name: "", email: "", locale: "ru", is_active: true };

export function UsersPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const errText = useErrorText();
  const q = useQuery({ queryKey: ["users"], queryFn: () => api<{ items: User[] }>("/users") });
  const [form, setForm] = useState<Form | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (f: Form) => {
      if (f.id) {
        const body: Record<string, unknown> = { role: f.role, display_name: f.display_name, email: f.email || null, locale: f.locale, is_active: f.is_active };
        if (f.password) body.password = f.password;
        return api(`/users/${f.id}`, { method: "PATCH", body });
      }
      return api("/users", { method: "POST", body: { username: f.username, password: f.password, role: f.role, display_name: f.display_name, email: f.email || null, locale: f.locale } });
    },
    onSuccess: () => { setForm(null); setErr(null); void qc.invalidateQueries({ queryKey: ["users"] }); },
    onError: (e) => setErr(errText(e)),
  });
  return (
    <>
      <PageHead title={t("users.title")} actions={<button className="btn btn-primary" onClick={() => { setForm(blank); setErr(null); }}><Icon name="plus" />{t("common.add")}</button>} />
      {form && (
        <form className="card" style={{ marginBottom: 16 }} onSubmit={(e) => { e.preventDefault(); save.mutate(form); }} autoComplete="off">
          <div className="card-body stack">
            <div className="form-grid">
              <label className="field"><span>{t("users.username")} *</span><input className="input" required disabled={!!form.id} value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} /></label>
              <label className="field"><span>{form.id ? t("users.new_password") : `${t("users.password")} *`}</span><input className="input" type="password" autoComplete="new-password" minLength={10} required={!form.id} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /><span className="hint">{t("users.password_hint")}</span></label>
              <label className="field"><span>{t("users.role")}</span><select className="select" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>{ROLES.map((r) => <option key={r} value={r}>{t(`roles.${r}`)}</option>)}</select></label>
              <label className="field"><span>{t("users.display_name")}</span><input className="input" value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} /></label>
              <label className="field"><span>{t("users.email")}</span><input className="input" type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></label>
              <label className="field"><span>{t("common.language")}</span><select className="select" value={form.locale} onChange={(e) => setForm({ ...form, locale: e.target.value as Locale })}><option value="kk">Қазақша</option><option value="ru">Русский</option></select></label>
              {form.id && <label className="check"><input type="checkbox" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} />{t("users.is_active")}</label>}
            </div>
            {err && <div className="banner banner-error">{err}</div>}
            <div className="row"><button className="btn btn-primary" type="submit">{t("common.save")}</button><button className="btn" type="button" onClick={() => setForm(null)}>{t("common.cancel")}</button></div>
          </div>
        </form>
      )}
      <div className="card">
        {q.isLoading && <Loading />}
        {q.error && <div className="card-body"><ErrorBox error={q.error} /></div>}
        {q.data && (
          <div className="table-wrap">
          <table className="table">
            <thead><tr><th>{t("users.username")}</th><th>{t("users.display_name")}</th><th>{t("users.role")}</th><th>{t("common.language")}</th><th /></tr></thead>
            <tbody>
              {q.data.items.map((u) => (
                <tr key={u.id} style={{ opacity: u.is_active ? 1 : 0.55 }}>
                  <td className="mono">{u.username}</td>
                  <td>{u.display_name}<div className="small muted">{u.email}</div></td>
                  <td>{t(`roles.${u.role}`)}</td>
                  <td>{u.locale.toUpperCase()}</td>
                  <td className="num"><button className="btn btn-sm" onClick={() => { setForm({ id: u.id, username: u.username, password: "", role: u.role, display_name: u.display_name, email: u.email ?? "", locale: u.locale, is_active: u.is_active }); setErr(null); }}><Icon name="edit" />{t("common.edit")}</button></td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        )}
      </div>
    </>
  );
}
