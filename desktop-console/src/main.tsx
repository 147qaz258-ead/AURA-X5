import { Component, StrictMode, type ErrorInfo, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { DesktopWidget } from "./components/DesktopWidget";
import "./styles.css";
import "./productLayout.css";
import "./moonlake.css";

interface ErrorBoundaryState {
  error: Error | null;
}

class RootErrorBoundary extends Component<{ children: ReactNode }, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("[AURA] Root render error:", error, info.componentStack);
  }

  render() {
    if (this.state.error) {
      return (
        <main
          role="alert"
          style={{
            minHeight: "100vh",
            padding: "32px",
            background: "#12141a",
            color: "#f4f6fb",
            fontFamily: "system-ui, -apple-system, sans-serif",
          }}
        >
          <h1 style={{ margin: "0 0 12px", fontSize: "20px" }}>AURA 桌面控制台界面启动异常</h1>
          <p style={{ margin: "0 0 16px", opacity: 0.85 }}>
            前端渲染过程中发生未处理异常，已阻止白屏。请记录下方错误信息后重试。
          </p>
          <pre
            style={{
              padding: "16px",
              borderRadius: "8px",
              background: "#1c2029",
              overflow: "auto",
              whiteSpace: "pre-wrap",
              fontSize: "13px",
            }}
          >
            {this.state.error.stack || this.state.error.message}
          </pre>
          <button
            type="button"
            onClick={() => window.location.reload()}
            style={{
              marginTop: "16px",
              padding: "8px 16px",
              borderRadius: "6px",
              border: "1px solid #3a4254",
              background: "#263044",
              color: "#f4f6fb",
              cursor: "pointer",
            }}
          >
            重新加载界面
          </button>
        </main>
      );
    }
    return this.props.children;
  }
}

window.addEventListener("error", (event) => {
  console.error("[AURA] Uncaught window error:", event.error || event.message);
});

window.addEventListener("unhandledrejection", (event) => {
  console.error("[AURA] Unhandled promise rejection:", event.reason);
});

const rootEl = document.getElementById("root");
if (!rootEl) {
  throw new Error("AURA root container (#root) not found");
}

createRoot(rootEl).render(
  <StrictMode>
    <RootErrorBoundary>
      {new URLSearchParams(window.location.search).get("widget") === "1" ? <DesktopWidget /> : <App />}
    </RootErrorBoundary>
  </StrictMode>,
);


