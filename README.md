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
source .venv/Scripts/activate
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
