import { defineConfig, devices } from "@playwright/test";
import { loadEnv } from "vite";

const env = loadEnv("test", "..", "BWD_");
const baseURL = `http://${env.BWD_WEB_HOST || "127.0.0.1"}:${env.BWD_WEB_PORT || 5173}`;

// Image prerequisites: matching offline Chromium, its Linux shared libraries,
// and Noto Sans CJK SC or WenQuanYi Micro Hei. Visual specs begin at Ticket 13.
export default defineConfig({
  testDir: "./tests",
  webServer: { command: "pnpm dev", url: baseURL, reuseExistingServer: !process.env.CI },
  use: {
    ...devices["Desktop Chrome"],
    baseURL,
    viewport: { width: 1440, height: 900 },
    launchOptions: { executablePath: env.BWD_CHROMIUM_EXECUTABLE || undefined },
  },
});
