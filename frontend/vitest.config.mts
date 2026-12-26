import { dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

const root = dirname(fileURLToPath(import.meta.url));

// Frontend unit/component tests. `@/...` mirrors the tsconfig path alias (@/* -> ./*).
// Vite's Oxc transformer picks up the automatic JSX runtime from tsconfig.json.
export default defineConfig({
  resolve: { alias: { "@": root } },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./vitest.setup.ts"],
    include: ["app/**/*.{test,spec}.{ts,tsx}"],
    css: false,
  },
});
