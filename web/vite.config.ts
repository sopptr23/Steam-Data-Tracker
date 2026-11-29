/// <reference types="vitest/config" />
// Vite settings for the app. While developing, any /api request goes to the Python API on
// port 8000, so the page and the API look like one site to the browser.
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: { "/api": "http://127.0.0.1:8000" },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test-setup.ts"],
  },
});
