import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

/** Shared Vite config: each app only picks its dev port. */
export const appConfig = (port: number) =>
  defineConfig({
    plugins: [react(), tailwindcss()],
    server: {
      host: true,
      port,
      strictPort: true,
      allowedHosts: [".localhost"],
      // Only used when running Vite without the nginx container in front.
      proxy: Object.fromEntries(
        ["/api", "/health"].map((p) => [p, process.env.API_PROXY_TARGET ?? "http://localhost:8000"]),
      ),
    },
  });
