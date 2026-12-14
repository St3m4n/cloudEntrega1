# Front React compilado con Vite y servido por nginx en el puerto 8081 (detrás del ALB y API Gateway).
# Los IDs de Entra son públicos (van en el JavaScript del navegador) y se pasan como build args.
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG VITE_ENTRA_TENANT_ID
ARG VITE_SPA_CLIENT_ID
ARG VITE_API_CLIENT_ID
# Vacío: el front llama al API en su mismo origen (API Gateway).
ARG VITE_BFF_BASE_URL=
RUN test -n "$VITE_ENTRA_TENANT_ID" && test -n "$VITE_SPA_CLIENT_ID" && test -n "$VITE_API_CLIENT_ID" \
    && npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8081
