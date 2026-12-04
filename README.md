# CRM ROCAL — PWA + Flask + Postgres (Vercel)

## Estructura
- `public/`  frontend PWA (index.html, manifest, sw.js, íconos). Vercel lo sirve como estático.
- `api/index.py` entrada serverless de Vercel. `crm_app.py` API Flask (login, CRUD, cotizaciones, import/export).
- `vercel.json` rutas y cabeceras. `requirements.txt` dependencias.
- Sin `DATABASE_URL` usa SQLite local (`crm.db`); con `DATABASE_URL` usa Postgres.

## Desplegar en Vercel
1. Sube esta carpeta a un repositorio de GitHub (o usa `vercel` desde la terminal).
2. En vercel.com: Add New > Project > importa el repositorio (Framework: Other).
3. En el proyecto: Storage > Create Database > **Neon (Postgres)** > conéctala al proyecto.
   Esto agrega automáticamente `DATABASE_URL` / `POSTGRES_URL`.
4. Settings > Environment Variables, agrega:
   - `SECRET_KEY`  cadena larga aleatoria (`python -c "import secrets;print(secrets.token_hex(32))"`)
   - `CRM_ADMIN_EMAIL`  correo del administrador inicial
   - `CRM_ADMIN_PASSWORD`  contraseña inicial (8+ caracteres)
   - `CRM_DEMO=0`  (opcional) para no cargar datos de ejemplo
5. Deploy. La primera petición crea las tablas y el usuario administrador. Después del primer login
   cambia la contraseña en Mi cuenta y puedes quitar `CRM_ADMIN_PASSWORD`.
6. Abre la URL (HTTPS) y usa "Instalar app" del navegador para instalar la PWA.

## Local
    python -m venv venv && venv\Scripts\activate   (macOS/Linux: source venv/bin/activate)
    pip install -r requirements.txt
    python crm_app.py        -> http://localhost:8000   (SQLite; imprime la contraseña inicial)
Para probar contra Neon: `vercel env pull .env.local` y exporta `DATABASE_URL` antes de ejecutar.

## Límites conocidos
- Importar CSV: máx. 4 MB / 3000 filas por archivo (límite de Vercel). Sin conexión la app es de solo lectura.
- Sin límite de intentos de login ni envío de correos todavía.
