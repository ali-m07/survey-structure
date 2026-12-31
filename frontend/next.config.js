/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  output: 'standalone',
  // Allow bounded AI generation requests to finish before the proxy times out.
  experimental: { proxyTimeout: 100000 },
  i18n: { locales: ['fa', 'en', 'fr'], defaultLocale: 'fa' },
  // Preserve DRF URL slashes so POST requests do not become redirecting GETs.
  skipTrailingSlashRedirect: true,
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
        ],
      },
      {
        // Public survey pages set their own authorized frame ancestors.
        source: "/:path((?!survey/).*)",
        headers: [
          { key: "Content-Security-Policy", value: "object-src 'none'; base-uri 'self'; frame-ancestors 'none'" },
          { key: "X-Frame-Options", value: "DENY" },
        ],
      },
    ];
  },
  async rewrites() {
    return [
      {
        source: "/:locale(fa|en|fr)/api/:path*",
        // Match Next's internal locale prefix, but keep Django API URLs unprefixed.
        locale: false,
        destination: `${process.env.API_PROXY_URL || "http://localhost:8003"}/api/:path*/`,
      },
    ];
  },
};
module.exports = nextConfig;
