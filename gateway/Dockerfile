# ==============================================================================
# TicketWar – Multi-Stage Gateway + Frontend Build Dockerfile
# Stage 1: Build Vue 3 Frontend -> Stage 2: Nginx 1.27 Alpine API Gateway + CDN
# ==============================================================================
FROM node:20-alpine AS frontend-builder
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm install
COPY frontend/ ./
RUN npm run build

FROM nginx:1.27-alpine
COPY gateway/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=frontend-builder /frontend/dist /usr/share/nginx/html
EXPOSE 80
