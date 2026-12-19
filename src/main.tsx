import { PageBoundary } from "./components/PageBoundary";
import { StrictMode, Suspense, lazy } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./styles.css";

const Admin = lazy(()=>import("./Admin"));
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {location.pathname === "/operator" ? (
      <PageBoundary>
        <Suspense fallback={<p>正在打开管理页…</p>}><Admin /></Suspense>
      </PageBoundary>
    ) : <App />}
  </StrictMode>,
);
