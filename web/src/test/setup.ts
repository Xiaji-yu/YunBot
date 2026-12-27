import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { initTheme } from "../lib/theme";
import { afterEach } from "vitest";

initTheme();

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
  window.history.replaceState(null, "", "/");
  initTheme();
});
