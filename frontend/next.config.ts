import type { NextConfig } from "next";

// The browser only ever talks to this site; /api is passed on to the Python service.
// Read at build time, so the Docker image sets it as a build argument.
const apiUrl = process.env.API_URL ?? "http://127.0.0.1:8000";

// Pages may load and contact this site only. Next.js needs its own inline scripts, and eval while developing.
const policy = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${process.env.NODE_ENV === "development" ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self' data:",
  "frame-src 'self' https://*.gem.gov.in", // bid PDFs are downloaded in a frame that is out of sight
  "frame-ancestors 'self'",
  "base-uri 'self'",
  "form-action 'self'",
  "object-src 'none'",
].join("; ");

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "same-origin" },
  { key: "X-Frame-Options", value: "SAMEORIGIN" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=()" },
  { key: "Content-Security-Policy", value: policy },
];

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  turbopack: { rules: { "*.css": { loaders: ["@tailwindcss/turbopack"] } } },
  // Next.js would cut an upload at 10 MB and give up after 30 seconds. On a server, Caddy sends /api past it.
  experimental: { proxyClientMaxBodySize: "1gb", proxyTimeout: 600_000 },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiUrl}/api/:path*` }];
  },
  async headers() {
    return [{ source: "/((?!api/).*)", headers: securityHeaders }];
  },
};

export default nextConfig;
