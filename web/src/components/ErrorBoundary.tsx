import { Component, type ReactNode } from "react";
import i18n from "../i18n";

/** Ошибка отрисовки одной страницы не должна гасить весь интерфейс оператора. */
export class ErrorBoundary extends Component<{ children: ReactNode; resetKey?: string }, { error: Error | null }> {
  state = { error: null as Error | null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidUpdate(prev: { resetKey?: string }) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null });
  }

  render() {
    if (this.state.error)
      return (
        <div className="banner banner-error" role="alert">
          <span style={{ flex: 1 }}>{i18n.t("errors.ui_crash")}</span>
          <button className="btn btn-sm" onClick={() => window.location.reload()}>
            {i18n.t("common.retry")}
          </button>
        </div>
      );
    return this.props.children;
  }
}
