import { defineConfig } from "vite";

// Tauri serves the built files; the dev server is only for `tauri dev` on this computer.
export default defineConfig({
  clearScreen: false,
  server: { port: 1420, strictPort: true },
  envPrefix: ["VITE_", "TAURI_ENV_"],
  build: { target: "es2022", outDir: "dist", emptyOutDir: true, sourcemap: false },
});
