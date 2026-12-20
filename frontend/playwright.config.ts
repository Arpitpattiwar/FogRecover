import { defineConfig, devices } from "@playwright/test";
import { fileURLToPath } from "node:url";

const apiPort = process.env.FOGRECOVER_E2E_API_PORT ?? "18866";
const webPort = process.env.FOGRECOVER_E2E_WEB_PORT ?? "18867";
const backend = `http://127.0.0.1:${apiPort}`;
const external = process.env.FOGRECOVER_E2E_BASE_URL;
const frontend = external ?? `http://127.0.0.1:${webPort}`;
const python = process.env.FOGRECOVER_PYTHON ?? "python";

export default defineConfig({
  testDir: "./tests",
  use: {
    ...devices["Desktop Chrome"],
    baseURL: frontend,
    channel: process.env.FOGRECOVER_BROWSER_CHANNEL,
  },
  webServer: external ? undefined : [
    {
      command: `"${python}" -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port ${apiPort}`,
      cwd: fileURLToPath(new URL("../", import.meta.url)),
      url: `${backend}/health`,
    },
    {
      command: `node ./node_modules/vite/bin/vite.js --host 127.0.0.1 --port ${webPort} --strictPort`,
      env: { FOGRECOVER_API_URL: backend },
      url: frontend,
    },
  ],
});
