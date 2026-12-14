# Frontend Pedidos360

React 19, TypeScript, Vite y MSAL. Incluye login con Microsoft Entra ID, panel por rol, catálogo, pedidos, reportes, auditoría y la vista de Kafka. Todas las llamadas de negocio pasan por API Gateway y el BFF, y adjuntan el access token de la API (`Authorization: Bearer`).

## Desarrollo

```powershell
Copy-Item .env.example .env.local
# Completar los tres IDs de Entra y VITE_BFF_BASE_URL (http://localhost:8080 o la URL de API Gateway, sin /api).
npm ci
npm run dev
```

El callback de MSAL es `/redirect.html`; debe estar registrado como redirect URI SPA (por ejemplo `http://localhost:5173/redirect.html`).

## Imagen para AWS

`Dockerfile` compila el front y lo sirve con nginx en el puerto 8081 (`nginx.conf`, con fallback de rutas de la SPA). Los IDs públicos de Entra se pasan como build args; `scripts/publish-images.ps1` los toma de `tmp/lab/inputs.json`. Sin `VITE_BFF_BASE_URL`, el front llama al API en su mismo origen, que en AWS es el API Gateway.

## Verificar

```powershell
npm run build
npm run lint
```

Roles: Admin, Operator, Customer y Auditor. Un token sin roles no recibe privilegios. Las rutas se protegen en el front (`RequiereRol`) y la autorización efectiva se vuelve a aplicar en cada microservicio.
