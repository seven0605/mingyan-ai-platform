import { Component, type ReactNode } from "react";
import { RefreshCw } from "lucide-react";

type Props = { children: ReactNode; home?: () => void };

// Lazy modules can disappear while a tab stays open through an upgrade.
// Keep navigation available. A reload may discard edits, so never trigger it automatically.
export class PageBoundary extends Component<Props> {
  state = { failed: false, checking: false, offline: false };
  private check?: AbortController;

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentWillUnmount() {
    this.check?.abort();
    this.check = undefined;
  }

  private reload = async () => {
    if (this.check) return;
    const check = new AbortController();
    this.check = check;
    this.setState({ checking: true, offline: false });
    const timer = window.setTimeout(() => check.abort(), 5000);
    try {
      const result = await fetch("/api/health", {
        cache: "no-store", redirect: "error", signal: check.signal,
      });
      if (!result.ok || (await result.json()).status !== "ok") throw Error("offline");
      if (this.check === check && !check.signal.aborted) window.location.reload();
    } catch {
      if (this.check === check) this.setState({ offline: true });
    } finally {
      window.clearTimeout(timer);
      if (this.check === check) {
        this.check = undefined;
        this.setState({ checking: false });
      }
    }
  };

  render() {
    if (!this.state.failed) return this.props.children;
    const { checking, offline } = this.state;
    return (
      <section className="part-load-failure" aria-labelledby="page-error-title">
        <h1 id="page-error-title">页面暂时无法打开</h1>
        <p role="alert">
          {offline
            ? "暂时连不上本机服务。请确认明琰已启动，再重新加载。"
            : "如果刚更新了明琰，请重新加载此页。已保存的项目会保留。"}
        </p>
        <div>
          <button className="button primary" type="button" disabled={checking} onClick={this.reload}>
            <RefreshCw size={16} className={checking ? "spinning" : ""} />
            {checking ? "正在连接…" : "重新加载此页"}
          </button>
          {this.props.home && (
            <button className="button secondary" type="button" onClick={this.props.home}>返回首页</button>
          )}
        </div>
      </section>
    );
  }
}
