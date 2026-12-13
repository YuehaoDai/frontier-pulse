import { existsSync, lstatSync, readFileSync } from "node:fs";
import { extname, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";
import type { Plugin } from "vite";

const liveDataRoot = resolve(fileURLToPath(new URL("../.frontier-pulse/live-data", import.meta.url)));

function serveLiveData(): Plugin {
  return {
    name: "frontier-pulse-live-data",
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const rawUrl = (req.url ?? "").split("?")[0];
        if (!rawUrl.startsWith("/data/") || !existsSync(resolve(liveDataRoot, "manifest.json"))) {
          return next();
        }
        const relative = decodeURIComponent(rawUrl.slice("/data/".length)).replace(/^\/+/, "");
        if (!relative || relative.includes("..") || relative.includes("\\")) {
          return next();
        }
        const target = resolve(liveDataRoot, relative);
        if (!target.startsWith(liveDataRoot + sep) || !existsSync(target)) {
          return next();
        }
        try {
          const stat = lstatSync(target);
          if (!stat.isFile() || stat.isSymbolicLink()) return next();
          const mime = extname(target) === ".json"
            ? "application/json; charset=utf-8"
            : "text/plain; charset=utf-8";
          res.setHeader("Content-Type", mime);
          res.setHeader(
            "Cache-Control",
            relative.startsWith("snapshots/")
              ? "public, max-age=31536000, immutable"
              : "no-cache",
          );
          res.end(readFileSync(target));
        } catch {
          next();
        }
      });
    },
  };
}

export default defineConfig({
  base: "./",
  plugins: [serveLiveData()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("node_modules/zod")) return "vendor-zod";
          return undefined;
        },
      },
    },
  },
  server: {
    host: "127.0.0.1",
  },
  preview: {
    host: "127.0.0.1",
  },
  test: {
    include: ["test/**/*.test.ts"],
  },
});
