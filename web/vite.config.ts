import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, "..", "BWD_");
  const target = `http://${env.BWD_API_HOST || "127.0.0.1"}:${env.BWD_API_PORT || 8000}`;
  const server = {
    host: env.BWD_WEB_HOST || "127.0.0.1",
    port: Number(env.BWD_WEB_PORT || 5173),
    strictPort: true,
    proxy: { "/api": target, "/readyz": target },
  };
  return {
    plugins: [react(), tailwindcss()],
    resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
    server, preview: server,
  };
});
