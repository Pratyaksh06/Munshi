import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const backend = "http://127.0.0.1:8787";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", emptyOutDir: true, sourcemap: false },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      // Dev only: forward API calls to the backend as if they came from its own origin,
      // so the backend's Host/Origin checks stay strict.
      "/api": {
        target: backend,
        changeOrigin: true,
        headers: { origin: backend },
      },
    },
  },
});
