# Dev image for the three Vite apps; source is bind-mounted over /app by compose.
FROM node:22-slim
WORKDIR /app
COPY package.json package-lock.json ./
COPY apps/storefront/package.json apps/storefront/
COPY apps/merchant/package.json apps/merchant/
COPY apps/admin/package.json apps/admin/
COPY packages/config/package.json packages/config/
COPY packages/ui/package.json packages/ui/
COPY packages/api-client/package.json packages/api-client/
RUN npm ci
COPY . .
