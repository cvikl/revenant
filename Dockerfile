FROM node:24-slim AS web
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY index.html tsconfig.json vite.config.ts ./
COPY src ./src
COPY public ./public
COPY tests ./tests
COPY seed ./seed
RUN npm run build

FROM python:3.12-slim
RUN useradd --create-home --uid 10001 revenant
WORKDIR /app
COPY server ./server
COPY seed ./seed
COPY --from=web /app/dist ./dist
ENV REVENANT_CACHE_DIR=/tmp/revenant-cache
USER revenant
EXPOSE 8000
CMD ["python3", "-m", "server", "--host", "0.0.0.0"]
