import type { NextConfig } from "next";

/**
 * The browser always talks to same-origin `/api/v1/*`; Next proxies to the backend.
 * API_ORIGIN is a server-side variable (never NEXT_PUBLIC_) so it is not shipped to the client.
 */
const API_ORIGIN = (process.env.API_ORIGIN ?? "http://localhost:8000").replace(/\/+$/, "");

// On Vercel the backend runs elsewhere; fail the build rather than ship a proxy pointing at localhost.
if (process.env.VERCEL) {
  if (!process.env.API_ORIGIN || /^https?:\/\/(localhost|127\.0\.0\.1)(:|\/|$)/.test(API_ORIGIN)) {
    throw new Error("API_ORIGIN must be set to the public HTTPS URL of the FastAPI backend in the Vercel project settings.");
  }
  if (!API_ORIGIN.startsWith("https://")) {
    throw new Error(`API_ORIGIN must use https:// on Vercel (got ${API_ORIGIN}).`);
  }
}

const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  async rewrites() {
    return [
      {
        source: "/api/v1/:path*",
        destination: `${API_ORIGIN}/api/v1/:path*`,
      },
    ];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "same-origin" },
        ],
      },
    ];
  },
};

export default nextConfig;
