import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The build lands in ../web, which `uv run web` serves as-is (no Node needed to demo).
// web/samples/ is kept: emptyOutDir is off and the build script clears only web/assets.
export default defineConfig({
  plugins: [react()],
  base: "./",
  build: { outDir: "../web", emptyOutDir: false },
  server: { port: 5173, proxy: { "/api": "http://localhost:8787" }, fs: { allow: [".."] } },
});
