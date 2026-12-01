FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm ci

FROM node:22-alpine AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
ARG NEXT_OUTPUT=standalone
ARG NEXT_IGNORE_LINT=false
ARG NEXT_IGNORE_TYPE_ERRORS=false
# No keys at build time: NEXT_PUBLIC_* values are inlined into the browser bundle, so
# OMDb / TMDB lookups go through the backend, which holds the keys. (The disc ripper
# URL is runtime-only too: DISC_RIPPER_URL, read by the server-side /api/disc-ripper proxy.)
ENV NEXT_OUTPUT=$NEXT_OUTPUT
ENV NEXT_IGNORE_LINT=$NEXT_IGNORE_LINT
ENV NEXT_IGNORE_TYPE_ERRORS=$NEXT_IGNORE_TYPE_ERRORS
RUN npm run build

FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production

# ffmpeg/ffprobe: the /api/disc-ripper proxy transcodes rip previews and probes durations.
RUN apk add --no-cache ffmpeg && \
    addgroup --system --gid 1001 nodejs && \
    adduser --system --uid 1001 nextjs

COPY --from=builder /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs
EXPOSE 3000
ENV PORT=3000
ENV HOSTNAME="0.0.0.0"
CMD ["node", "server.js"]
