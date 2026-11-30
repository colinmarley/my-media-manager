import { readFileSync } from 'node:fs';

// Shown in the top bar's menu. A build can pass its own (a release tag, say); else package.json's.
const appVersion = process.env.NEXT_PUBLIC_APP_VERSION
  || JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8')).version
  || '';

/** @type {import('next').NextConfig} */
const nextConfig = {
  env: {
    NEXT_PUBLIC_APP_VERSION: appVersion,
  },
  output: process.env.NEXT_OUTPUT === 'standalone' ? 'standalone' : undefined,
  serverExternalPackages: ['pino'],
  eslint: {
    ignoreDuringBuilds: process.env.NEXT_IGNORE_LINT === 'true',
  },
  typescript: {
    ignoreBuildErrors: process.env.NEXT_IGNORE_TYPE_ERRORS === 'true',
  },
  // Old URLs (bookmarks, links in notes) keep working. `permanent: false` so a
  // browser does not cache a redirect we may still change.
  async redirects() {
    const moved = [
      ['/ingress-automation', '/inbox'],
      ['/admin/disc-ripper', '/rip'],
      ['/admin/tape-ingest', '/tape'],
      ['/dashboard/my-library/:path*', '/titles/:path*'],
      ['/dashboard/physical-media/:path*', '/discs/:path*'],
      ['/dashboard/wishlist', '/wishlist'],
      ['/dashboard/stats', '/stats'],
      ['/organize/todo', '/todo'],
    ];
    const adminView = (view, destination) => ({
      source: '/admin',
      has: [{ type: 'query', key: 'view', value: view }],
      destination,
      permanent: false,
    });
    return [
      ...moved.map(([source, destination]) => ({ source, destination, permanent: false })),
      // Compliance is part of To-Do now, Extras Review part of the Inbox.
      adminView('LibraryCompliance', '/todo?kind=needs_rename'),
      adminView('ExtrasReview', '/inbox?view=extras'),
      // Catalog Records is gone: a title is edited on its own page.
      { source: '/admin', destination: '/titles', permanent: false },
    ];
  },
  async rewrites() {
    return [
      // Note: do not add a rewrite for /api/backend/* as this is handled
      // by the Next.js API route at src/app/api/backend/[...path]/route.ts
      // which correctly forwards all HTTP methods including POST.
    ];
  },
};

export default nextConfig;
