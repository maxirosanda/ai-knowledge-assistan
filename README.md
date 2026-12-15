# AI Knowledge Assistant — base del proyecto

Base mínima con Python 3.12, FastAPI, Pydantic Settings y frontend estático servido por el mismo proceso.

## Requisitos

- Python 3.12.x
- pip

## Instalación (Windows PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -r requirements-dev.txt  # opcional, para ejecutar tests
Copy-Item .env.example .env
```

## Instalación (Linux / macOS)

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -r requirements-dev.txt  # opcional, para ejecutar tests
cp .env.example .env
```

## Ejecución

Desde la raíz del proyecto:

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- Frontend: http://127.0.0.1:8000/
- Salud: http://127.0.0.1:8000/health
- Swagger (solo desarrollo): http://127.0.0.1:8000/docs
- Recursos estáticos: http://127.0.0.1:8000/static/...

## Configuración

`app/core/config.py` centraliza la configuración mediante `pydantic-settings`. Las variables del entorno del proceso tienen prioridad sobre `.env`. Los valores desconocidos se ignoran para permitir ampliar la configuración en etapas futuras.

`.env.example` no contiene secretos. No versionar `.env`.

## Pruebas

```bash
pytest
```

## Alcance de esta etapa

Incluye configuración, fábrica FastAPI, `GET /health`, frontend estático, dependencias mínimas y archivos de proyecto. No incluye autenticación, OpenAI, Pinecone, RAG, ingesta ni agentes.

## Autenticación local (editor y lector)

La aplicación admite exactamente dos cuentas, configuradas exclusivamente en el `.env` del backend. No existe registro ni alta de usuarios.

1. Copiá `.env.example` a `.env` si todavía no existe.
2. Generá un hash por contraseña de forma interactiva (no se muestra ni se guarda la contraseña):

   ```powershell
   python scripts/hash_password.py
   ```

   Pegá cada hash Argon2id resultante en `AUTH_EDITOR_PASSWORD_HASH` y `AUTH_LECTOR_PASSWORD_HASH`.
3. Generá una clave JWT independiente y aleatoria. En PowerShell:

   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

   Pegala en `JWT_SECRET_KEY`. No reutilices claves de OpenAI, Pinecone ni otras aplicaciones.
4. Elegí dos nombres diferentes en `AUTH_EDITOR_USERNAME` y `AUTH_LECTOR_USERNAME`. No hay endpoints para crear, modificar ni registrar usuarios.
5. Para desarrollo local HTTP, usá `AUTH_COOKIE_SECURE=false` y `AUTH_COOKIE_SAMESITE=lax`. En producción detrás de HTTPS, configurá `APP_ENV=production`, `APP_BASE_URL=https://tu-dominio`, `AUTH_COOKIE_SECURE=true` y mantené `AUTH_COOKIE_SAMESITE=lax`.
6. Iniciá el servidor. Entrá a `/` e ingresá con cualquiera de las dos cuentas. El rol se muestra luego de verificar la sesión. `/api/auth/me` permite consultar la sesión; `/api/auth/logout` la cierra.

La cookie JWT es HttpOnly, SameSite y tiene expiración. Todas las rutas bajo `/api/`, salvo `POST /api/auth/login`, exigen sesión. Por defecto las rutas GET permiten lector y editor; todos los métodos POST/PUT/PATCH/DELETE requieren editor y un Origin/Referer del mismo origen configurado. `/health` permanece público. Las rutas de documentación solo se habilitan en desarrollo.

La limitación de intentos incluida es en memoria por proceso/IP: para despliegues con múltiples workers/instancias debe reemplazarse por un limitador compartido (por ejemplo Redis) y ubicarse detrás de un proxy confiable correctamente configurado.
