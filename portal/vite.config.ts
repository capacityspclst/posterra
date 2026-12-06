import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development, run the Platform API on :8090 and sign in with a forwarded
// token (see portal/README.md). The built console is served by the Platform API.
export default defineConfig({
  plugins: [react()],
  // Static preview serves the packaged demo theme from dist-demo.
  preview: { proxy: {} },
  server: {
    proxy: {
      "/api": "http://localhost:8090",
      "/theme": "http://localhost:8090",
    },
  },
});
