FROM node:24-slim AS build
WORKDIR /srv
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG API_URL=http://api:8000
ENV API_URL=$API_URL
RUN npm run build

FROM node:24-slim
WORKDIR /srv
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
COPY --from=build --chown=node /srv/.next/standalone ./
COPY --from=build --chown=node /srv/.next/static ./.next/static
USER node
EXPOSE 3000
# On localhost the browser sends the cookies of every project ever run on this computer. Node's own limit of 16 KB
# is then soon reached, and every page answers with error 431.
CMD ["node", "--max-http-header-size=262144", "server.js"]
