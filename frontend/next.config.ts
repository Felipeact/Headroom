import type { NextConfig } from "next";
import { withSentryConfig } from "@sentry/nextjs/config";
import createNextIntlPlugin from "next-intl/plugin";

import { securityHeaders } from "./lib/security-headers";

const nextConfig: NextConfig = {
  // A statement PDF may be up to 10 MB (spec 17c); server actions default to 1 MB.
  experimental: { serverActions: { bodySizeLimit: "11mb" } },
  // Settings opens on its only built section (spec 17). Here rather than only in the page: a
  // redirect() in a page under the streaming (app) layout becomes a client-side redirect after
  // load, which interrupts whatever navigation comes next.
  async redirects() {
    return [{ source: "/settings", destination: "/settings/banks", permanent: false }];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

const withNextIntl = createNextIntlPlugin();

// Source maps upload only when SENTRY_AUTH_TOKEN, SENTRY_ORG and SENTRY_PROJECT are set.
export default withSentryConfig(withNextIntl(nextConfig), {
  silent: !process.env.CI,
  widenClientFileUpload: true,
  telemetry: false,
});
