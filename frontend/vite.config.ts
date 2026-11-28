import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, fileURLToPath(new URL("../", import.meta.url)), "");
  return {
    plugins: [react(), tailwindcss()],
    resolve: {
      alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
    },
    build: {
      rollupOptions: {
        output: {
          onlyExplicitManualChunks: true,
          manualChunks(module) {
            if (module.includes("/node_modules/recharts/")) return "charts";
          },
        },
      },
    },
    server: {
      port: Number(env.WEB_PORT ?? 5173),
      host: "127.0.0.1",
      strictPort: true,
      proxy: {
        "/api":
          env.API_PROXY_TARGET ?? `http://127.0.0.1:${env.API_PORT ?? 8000}`,
      },
    },
  };
});
