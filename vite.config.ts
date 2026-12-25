import { defineConfig } from "vitest/config";

export default defineConfig({
  root: "src",
  build: {
    outDir: "../dist",
    emptyOutDir: true,
    // The WebKitGTK that Ubuntu 24.04 ships.
    target: "safari17",
    rollupOptions: { input: { main: "src/index.html", chip: "src/chip.html" } },
  },
  server: { port: 5173, strictPort: true },
  test: {
    root: ".",
    include: ["test/**/*.test.{ts,tsx}"],
    environment: "happy-dom",
    restoreMocks: true,
  },
});
