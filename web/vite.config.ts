import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The build ships inside the python package, so users never need Node.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "../src/lucid_skill/web/static", emptyOutDir: true, chunkSizeWarningLimit: 1500 },
});
