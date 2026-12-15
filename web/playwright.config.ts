import { defineConfig, devices } from "@playwright/test";
import { loadEnv } from "vite";

const env = loadEnv("test", "..", "BWD_");

export default defineConfig({
  testDir: "./e2e",
  reporter: "list",
  workers: 1,
  use: {
    ...devices["Desktop Chrome"],
    baseURL: `http://${env.BWD_WEB_HOST || "127.0.0.1"}:${env.BWD_WEB_PORT || 5173}`,
    viewport: { width: 1440, height: 900 },
    launchOptions: { executablePath: env.BWD_CHROMIUM_EXECUTABLE || undefined },
  },
});
