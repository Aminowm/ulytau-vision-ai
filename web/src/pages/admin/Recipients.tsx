import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../../api/client";
import type { Locale, Module, Recipient, User } from "../../api/types";
import { Icon } from "../../components/Icon";
import { ErrorBox, Loading, PageHead, useErrorText } from "../../components/ui";
import { enabledModules, PRODUCT, uiMode } from "../../lib/mode";

type Form = Omit<Recipient, "id" | "channel"> & { id?: number };
const blank: Form = { name: "", module: uiMode() === "parking" ? "parking" : "yellow", address: "", locale: "ru", user_id: null, is_active: true };

export function RecipientsPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const errText = useErrorText();
  const list = useQuery({ queryKey: ["recipients"], queryFn: () => api<{ items: Recipient[] }>("/recipients") });
  const users = useQuery({ queryKey: ["users"], queryFn: () => api<{ items: User[] }>("/users") });
  const [form, setForm] = useState<Form | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (f: Form) => {
      const body = { name: f.name, module: f.module, channel: "email", address: f.address, locale: f.locale, user_id: f.module === "parking" ? f.user_id : null, is_active: f.is_active };
      return f.id ? api(`/recipients/${f.id}`, { method: "PATCH", body }) : api("/recipients", { method: "POST", body });
    },
    onSuccess: () => { setForm(null); setErr(null); void qc.invalidateQueries({ queryKey: ["recipients"] }); },
    onError: (e) => setErr(errText(e)),
  });
  const recipientUsers = users.data?.items.filter((u) => u.role === "recipient") ?? [];
  const uname = (id: number | null) => recipientUsers.find((u) => u.id === id)?.username;

  return (
    <>
      <PageHead title={t("recipients.title")} sub={t("recipients.sub")} actions={<button className="btn btn-primary" onClick={() => { setForm(blank); setErr(null); }}><Icon name="plus" />{t("common.add")}</button>} />
      {form && (
        <form className="card" style={{ marginBottom: 16 }} onSubmit={(e) => { e.preventDefault(); save.mutate(form); }}>
          <div className="card-body stack">
            <div className="form-grid">
              <label className="field"><span>{t("common.name")} *</span><input className="input" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
              <label className="field"><span>{t("recipients.module")}</span>
                <select className="select" value={form.module} onChange={(e) => setForm({ ...form, module: e.target.value as Module })}>
                  {enabledModules().map((m) => <option key={m} value={m}>{PRODUCT[m]}</option>)}
                </select>
              </label>
              <label className="field"><span>{t("recipients.email")} *</span><input className="input" type="email" required value={form.address} onChange={(e) => setForm({ ...form, address: e.target.value })} /></label>
              <label className="field"><span>{t("recipients.locale")}</span>
                <select className="select" value={form.locale} onChange={(e) => setForm({ ...form, locale: e.target.value as Locale })}>
                  <option value="kk">Қазақша</option><option value="ru">Русский</option>
                </select>
              </label>
              {form.module === "parking" && (
                <label className="field"><span>{t("recipients.user")}</span>
                  <select className="select" value={form.user_id ?? ""} onChange={(e) => setForm({ ...form, user_id: e.target.value ? Number(e.target.value) : null })}>
                    <option value="">{t("recipients.no_user")}</option>
                    {recipientUsers.map((u) => <option key={u.id} value={u.id}>{u.username}</option>)}
                  </select>
                </label>
              )}
              <label className="check"><input type="checkbox" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} />{t("common.active")}</label>
            </div>
            {err && <div className="banner banner-error">{err}</div>}
            <div className="row"><button className="btn btn-primary" type="submit">{t("common.save")}</button><button className="btn" type="button" onClick={() => setForm(null)}>{t("common.cancel")}</button></div>
          </div>
        </form>
      )}
      <div className="card">
        {list.isLoading && <Loading />}
        {list.error && <div className="card-body"><ErrorBox error={list.error} /></div>}
        {list.data && (
          <div className="table-wrap">
          <table className="table">
            <thead><tr><th>{t("common.name")}</th><th>{t("recipients.module")}</th><th>{t("recipients.channel")}</th><th>{t("recipients.user")}</th><th>{t("recipients.locale")}</th><th /></tr></thead>
            <tbody>
              {list.data.items.map((r) => (
                <tr key={r.id} style={{ opacity: r.is_active ? 1 : 0.55 }}>
                  <td><strong>{r.name}</strong><div className="small muted">{r.address}</div></td>
                  <td><span className={`badge ${r.module === "yellow" ? "b-yellow" : "b-parking"}`}>{r.module === "yellow" ? "Y" : "P"}</span></td>
                  <td>E-mail</td>
                  <td>{r.user_id ? uname(r.user_id) ?? r.user_id : <span className="faint">{t("recipients.no_user")}</span>}</td>
                  <td>{r.locale.toUpperCase()}</td>
                  <td className="num"><button className="btn btn-sm" onClick={() => { setForm({ ...r }); setErr(null); }}><Icon name="edit" />{t("common.edit")}</button></td>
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
