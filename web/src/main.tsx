import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./app/App";
import { initTheme } from "./lib/theme";
import "./styles/global.css";

initTheme();

const root = document.getElementById("root");
if (!root) {
  throw new Error("Web root element is missing");
}

createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
