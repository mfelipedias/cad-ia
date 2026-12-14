import { defineConfig, loadEnv } from "vite";
import { mockApi } from "./mock/api-mock.ts";

// npm run dev       → proxy de /api para BACKEND_URL (padrão http://127.0.0.1:18300)
// npm run dev:mock  → API simulada em memória (mock/api-mock.ts), sem backend
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const backend = process.env.BACKEND_URL || env.BACKEND_URL || "http://127.0.0.1:18300";
  const mock = mode === "mock";
  return {
    base: "./",
    oxc: { jsx: { runtime: "automatic", importSource: "preact" } },
    plugins: mock ? [mockApi()] : [],
    server: {
      host: "0.0.0.0",
      port: 18311,
      strictPort: true,
      proxy: mock ? undefined : { "/api": { target: backend, changeOrigin: true } },
    },
    preview: { host: "0.0.0.0", port: 18311 },
    worker: { format: "es" },
    build: { outDir: "dist", emptyOutDir: true, chunkSizeWarningLimit: 2000 },
  };
});
