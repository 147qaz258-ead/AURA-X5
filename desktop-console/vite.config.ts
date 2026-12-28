import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import type { Plugin } from "vite";
// @ts-expect-error -- Runtime Node ESM helper for Vite dev/preview LAN device discovery.
import { attachLanDiscoveryMiddleware } from "./scripts/lan-discovery-middleware.mjs";

function auraLanDiscoveryPlugin(): Plugin {
  return {
    name: "aura-lan-discovery",
    configureServer(server) {
      attachLanDiscoveryMiddleware(server.middlewares);
    },
    configurePreviewServer(server) {
      attachLanDiscoveryMiddleware(server.middlewares);
    },
  };
}

export default defineConfig({
  plugins: [react(), auraLanDiscoveryPlugin()],
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    host: "127.0.0.1",
  },
  envPrefix: ["VITE_", "TAURI_"],
  build: {
    // Windows 11 ships a modern evergreen WebView2; avoiding legacy transforms
    // also keeps the wallpaper bundle smaller and faster to wake.
    target: "esnext",
    minify: "oxc",
    sourcemap: false,
  },
  test: {
    environment: "jsdom",
    setupFiles: "./src/test/setup.ts",
    css: true,
    include: ["src/**/*.{test,spec}.{ts,tsx,js,jsx}", "browser-extension/**/*.test.js"],
  },
});
