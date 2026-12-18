import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `npm run dev` serves the page on :5174 and forwards /api to a running X2 On-Prem (run.py) on :8785.
// `npm run build` writes web/dist, which run.py serves - running X2 On-Prem needs no Node.js.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { port: 5174, proxy: { "/api": "http://127.0.0.1:8785" } },
  build: { outDir: "dist", emptyOutDir: true },
});
