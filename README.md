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
python -m venv .venv
source .venv/Scripts/activate
pip install -r requirements-dev.txt
pytest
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

## Chat con OpenAI (sin RAG en esta etapa)

Configurá en `.env` del backend `OPENAI_API_KEY`, `OPENAI_MODEL` (por defecto `gpt-4o-mini`) y opcionalmente `OPENAI_TIMEOUT_SECONDS` (30 segundos). La clave se lee exclusivamente desde Pydantic Settings en el servidor; nunca debe colocarse en el frontend ni versionarse.

`POST /api/chat` recibe `{"question":"Tu pregunta"}` y devuelve `{"answer":"...","model":"..."}`. Está protegido por la autenticación existente. Iniciá sesión como editor y enviá el origen de la aplicación en la petición. En esta etapa no consulta Pinecone ni otra base vectorial. `OpenAIChatService.generate_answer(question, context=None)` ya admite contexto opcional para conectar RAG más adelante.

Verificación: ejecutá `pytest`. Para una prueba real opcional, configurá `RUN_OPENAI_INTEGRATION=1` y `OPENAI_API_KEY` en el entorno y ejecutá `pytest tests/test_chat_openai_integration.py`. La prueba normal usa dependencias simuladas y no consume tokens.


## Ingesta documental: contratos y orquestación

El módulo independiente `app/ingestion/` incorpora recepción PDF/TXT, validación inicial, inspección real de páginas PDF con pypdf, planificación determinista de fragmentos, persistencia SQLite de documentos/fragmentos/estados/eventos/artefactos y contratos de las etapas. Incluye integración real con iLovePDF para la división de PDF extensos; la conversión multimodal, consolidación, chunking, embeddings e indexación siguen pendientes.

Endpoints (requieren sesión autenticada y rol editor):
- `POST /api/ingestion` — multipart `file`; registra documento y, para PDF de más de tres páginas, ejecuta la división con iLovePDF antes de devolver HTTP 202. Si falta `ILOVEPDF_SECRET_KEY`, el documento queda en estado fallido con un error tipado y la interfaz muestra el aviso de configuración.
- `GET /api/ingestion/capabilities` — informa si iLovePDF está configurado y el límite de páginas por fragmento; nunca devuelve la clave ni otros secretos.
- `GET /api/ingestion/{document_id}` — estado y fragmentos.
- `GET /api/ingestion/{document_id}/events` — historial de eventos.
- `POST /api/ingestion/{document_id}/retry` — reintenta únicamente etapas fallidas.

Límites configurables: `INGESTION_MAX_FILE_SIZE_MB`, `INGESTION_MAX_PDF_PAGES`, `INGESTION_FRAGMENT_PAGES`, `INGESTION_MAX_CONCURRENCY`, `INGESTION_TIMEOUT_SECONDS`, `INGESTION_MAX_RETRIES`, `INGESTION_BACKOFF_SECONDS`, `INGESTION_STORAGE_DIR`. Los TXT se validan como UTF-8 y generan un fragmento lógico sin páginas originales. PDF de hasta tres páginas se representa con un único fragmento y la etapa de división queda completada sin invocar servicios externos. Los PDF mayores se dividen con iLoveAPI en bloques consecutivos de hasta tres páginas, guardados en `data/ingestion/fragments/{document_id}/` con nombres deterministas. La integración usa la Secret Key mediante `X-Api-Key` exclusivamente desde el backend, y permite configurar región, timeout, reintentos y backoff con `ILOVEPDF_SECRET_KEY`, `ILOVEPDF_REGION`, `ILOVEPDF_TIMEOUT_SECONDS`, `ILOVEPDF_MAX_RETRIES` e `ILOVEPDF_BACKOFF_SECONDS`. Para PDFs de hasta tres páginas no se invoca iLovePDF.

### División de PDF con iLovePDF API

Flujo oficial usado por `app/ingestion/ilovepdf.py` (referencia: https://www.iloveapi.com/docs/api-reference):
`GET api.ilovepdf.com/v1/start/split/{region}` → `POST {server}/v1/upload` → `POST {server}/v1/process` (`tool=split`, `split_mode=ranges`, `ranges=1-3,4-6,7`) → `GET {server}/v1/download/{task}` (ZIP) → `DELETE {server}/v1/task/{task}`. La autenticación usa el header `X-Api-Key` (solo backend; no funciona si el proyecto de iLoveAPI está restringido por dominio).

- Un PDF de hasta 3 páginas es un único fragmento lógico y **nunca** invoca iLovePDF (tampoco exige `ILOVEPDF_SECRET_KEY`).
- Uno más largo se divide en rangos consecutivos de hasta 3 páginas (1–3, 4–6, 7–9…); el último puede ser menor. Cada fragmento registra `page_start`, `page_end`, `fragment_index` y `total_fragments`, y se guarda como `data/ingestion/fragments/{document_id}/{document_id}_fragment_0001_pages_0001-0003.pdf`.
- La documentación no define nombres ni orden de los archivos del ZIP: el orden se recupera comparando el texto de cada fragmento con el del original y, en PDFs escaneados (sin texto), se valida por cantidad de páginas esperada por rango. Cualquier discrepancia falla con error tipado y no deja archivos parciales.
- Timeout por request (`ILOVEPDF_TIMEOUT_SECONDS`), tope total (`ILOVEPDF_TOTAL_TIMEOUT_SECONDS`), reintentos acotados con backoff exponencial (`ILOVEPDF_MAX_RETRIES`, `ILOVEPDF_BACKOFF_SECONDS`). `process` nunca se reenvía sobre la misma tarea: ante un fallo transitorio se abre una tarea nueva y la anterior se elimina.
- La tarea remota se elimina siempre al terminar, con éxito o con error. No se registra contenido de los PDF, nombres de archivo del usuario ni credenciales.

Contrato de artefactos entre handlers: `conversions` (una entrada por fragmento, con `fragment_id`), `consolidated_markdown`, `semantic_chunks`, `content_validated` (booleano true) y `embeddings`. El orquestador bloquea las etapas posteriores cuando falta una conversión, Markdown consolidado, chunks, validación o embeddings. Las implementaciones especializadas deberán persistir sus resultados en esos contratos.

## Interfaz de carga y seguimiento documental

Luego de iniciar sesión, el panel **Documentos** permite a los usuarios con rol `editor` cargar uno o varios archivos PDF/TXT mediante selector o arrastrar y soltar. Los documentos cargados se muestran en un listado con tipo, tamaño, cantidad de páginas/fragmentos, fecha y estado. El listado se actualiza automáticamente cada 5 segundos.

Al abrir **Ver estado** se muestran las etapas del pipeline, los fragmentos planificados y el historial de eventos. El endpoint `GET /api/ingestion` devuelve el listado persistido; `GET /api/ingestion/{document_id}` y `GET /api/ingestion/{document_id}/events` alimentan el detalle.

**Alcance actual:** esta interfaz refleja fielmente los estados registrados por el módulo de ingesta. La recepción, validación y división iLovePDF quedan visibles; conversión Markdown, consolidación, chunking, embeddings e indexación se conectarán en etapas posteriores.


## División de PDF con iLoveAPI

La etapa de división usa la API REST oficial de iLoveAPI (iLovePDF) desde el backend.

### Credenciales

Configurar en `.env` (nunca en frontend ni en el repositorio):

```dotenv
ILOVEPDF_PUBLIC_KEY=identificador_publico_del_proyecto
ILOVEPDF_SECRET_KEY=secreto_del_proyecto
ILOVEPDF_REGION=us
ILOVEPDF_TIMEOUT_SECONDS=120
ILOVEPDF_MAX_RETRIES=2
ILOVEPDF_BACKOFF_SECONDS=1
```

La autenticación oficial utiliza un JWT HS256 firmado localmente con `ILOVEPDF_SECRET_KEY`; el identificador público del proyecto se envía como `jti`. Las solicitudes se autentican mediante `Authorization: Bearer <JWT>`. El JWT y las claves permanecen en el backend.

### Contrato utilizado

1. `GET https://api.ilovepdf.com/v1/start/split/{region}` crea la tarea y devuelve `server` y `task`.
2. `POST https://{server}/v1/upload` carga el PDF como multipart (`file`) junto con `task`; devuelve `server_filename`.
3. `POST https://{server}/v1/process` procesa la tarea `split` con `split_mode: fixed_range` y `fixed_range: 3`.
4. `GET https://{server}/v1/download/{task}` descarga el ZIP con los PDF generados.
5. `DELETE https://{server}/v1/task/{task}` elimina la tarea remota (limpieza best-effort).

Los PDF de hasta 3 páginas se mantienen como un único fragmento lógico y no llaman a iLoveAPI. Los más largos se dividen en rangos consecutivos de 3 páginas. Se valida el número de fragmentos, las páginas de cada PDF y la cobertura total. Los nombres locales son deterministas y están dentro de `data/ingestion/fragments/{document_id}/`.

### Limitación relevante

La API entrega los resultados empaquetados en ZIP. Se conserva el orden de las entradas del paquete y, cuando el PDF tiene texto extraíble, se contrasta el contenido de página con el original para recuperar el orden aunque los nombres remotos sean arbitrarios. En documentos escaneados sin texto extraíble no existe una clave de página original dentro de cada salida: se depende del orden de resultados que entrega iLoveAPI para `fixed_range`, y se valida la cantidad de páginas por fragmento. No se puede verificar semánticamente el orden de páginas de un PDF escaneado solo con su cantidad de páginas.

Documentación oficial: [Getting started / autenticación](https://www.iloveapi.com/docs/pdf-guides/getting-started), [flujo de procesamiento](https://www.iloveapi.com/docs/pdf-guides/common), [Split PDF](https://www.iloveapi.com/docs/pdf-guides/split-pdf-api).

## Conversión PDF a Markdown enriquecido (visión)

La etapa de conversión procesa cada fragmento PDF con una llamada independiente a OpenAI Responses API. El backend renderiza todas las páginas del PDF del fragmento a PNG con PyMuPDF, extrae texto auxiliar y envía ambos tipos de entrada (`input_text` + `input_image`, detalle `high`) al modelo configurado.

Variables configurables en `.env`:

```env
OPENAI_API_KEY=...
INGESTION_MARKDOWN_MODEL=gpt-4o
INGESTION_MARKDOWN_PROMPT_VERSION=1.0.0
INGESTION_MARKDOWN_RENDER_DPI=160
# INGESTION_MARKDOWN_PROMPT_PATH=app/ingestion/prompts/pdf_to_markdown_v1.md
```

El prompt versionado se encuentra en `app/ingestion/prompts/pdf_to_markdown_v1.md`. Para ejecutar únicamente esta etapa, abrí el detalle del documento en la interfaz y pulsá **Convertir fragmentos a Markdown**, o invocá `POST /api/ingestion/{document_id}/stages/markdown-conversion/run`. Cada resultado queda guardado como `.md` junto al PDF de su fragmento y registrado en los artefactos de ingesta. La validación exige una marca de página por cada página original y en orden; si falta una, la etapa falla y no se marca como completada.

Esta implementación no ejecuta consolidación, chunking, embeddings ni indexación. El modelo visual predeterminado es `gpt-4o`; se puede cambiar por otro modelo habilitado para visión y Responses API en la cuenta.

### Conversión automática de fragmentos PDF a Markdown

Después de completar la división (o inmediatamente para PDF de hasta el límite configurado), la etapa `conversion_markdown` se ejecuta automáticamente. Cada fragmento se procesa mediante una llamada independiente a OpenAI con imágenes de sus páginas y texto extraído auxiliar. El proceso se detiene al terminar esta etapa; no ejecuta consolidación ni chunking.

Si la conversión falla, el estado de la etapa queda como `fallido`, el detalle se guarda en el estado/eventos del documento y se muestra en la interfaz. Para documentos ya cargados, un usuario editor puede abrir el detalle y usar **Reintentar conversión a Markdown**.


## Segmentación semántica del Markdown canónico

Una vez consolidado `documents/{nombre_original}_{document_id_corto}/document.md`, la etapa `chunking_semantico` realiza una segunda llamada a OpenAI mediante Responses API + Structured Outputs (Pydantic). El prompt versionado está en `app/ingestion/prompts/semantic_chunking_v1.md`.

- Modelo configurable: `INGESTION_CHUNKING_MODEL` (predeterminado `gpt-4o-mini`).
- Salida auditada: `documents/{nombre_original}_{document_id_corto}/chunks.json`.
- Reconstrucción: `GET /api/ingestion/{document_id}/reconstruct/{version}`.
- Consulta de chunks: `GET /api/ingestion/{document_id}/chunks`.
- Reintento manual: `POST /api/ingestion/{document_id}/stages/semantic-chunking/run`.

El backend valida que los contenidos concatenados (descontando únicamente prefijos de solapamiento explícitos y verificables) reconstruyan carácter por carácter `document.md`, que los índices y páginas sean válidos y que los hashes coincidan. Una respuesta rechazada, incompleta o inválida no habilita las etapas de embeddings ni de indexación. Los IDs lógicos y de vector son deterministas por documento, versión e índice.

### Timeout de chunking semántico

La segmentación semántica analiza el Markdown canónico completo y dispone de un timeout independiente del resto de llamadas a OpenAI. El valor predeterminado es `INGESTION_CHUNKING_TIMEOUT_SECONDS=600` (10 minutos); el timeout de la etapa del orquestador es 60 segundos mayor para permitir que el cliente cierre correctamente la solicitud. Los reintentos se controlan desde el orquestador, evitando reintentos internos duplicados del SDK. Si el documento supera reiteradamente este límite, debe procesarse por secciones/páginas con validación exacta de reconstrucción, no simplemente aumentar indefinidamente el timeout.


### Segmentación semántica v1.1.0

La segmentación propone anclas literales (`start_anchor`) en lugar de copiar el cuerpo de cada chunk. El backend resuelve esas anclas sobre `document.md` y extrae los segmentos directamente del Markdown canónico. Así se preservan exactamente espacios, saltos de línea, fórmulas, tablas y marcadores de página. Si un ancla falta, es ambigua o no cubre el inicio del documento, la etapa se rechaza antes de guardar `chunks.json` o habilitar embeddings.

### Corrección de metadatos de páginas en chunking semántico

Los campos `page_start` y `page_end` persistidos se derivan exclusivamente de los
marcadores `<!-- Página original: N -->` presentes en el contenido literal extraído
por el backend. Las propuestas de OpenAI se consideran orientativas: si difieren,
se reemplazan y se agrega una advertencia auditable al chunk. Si un segmento no
contiene marcadores, ambos campos quedan en `null` y se registra una advertencia.
Los marcadores que exceden `total_pages` siguen provocando el rechazo de la etapa.

### Segmentación semántica por bloques (prompt 2.0.0)

La segunda llamada a OpenAI ya no solicita anclas literales ni copia de fragmentos Markdown. El backend divide `document.md` en bloques indivisibles con identificadores locales (`B000001`, etc.) y conserva exactamente el texto original de cada bloque. OpenAI devuelve únicamente agrupaciones ordenadas de esos identificadores y metadatos semánticos. El backend exige que todos los IDs aparezcan exactamente una vez, en el orden original y sin huecos; luego reconstruye cada chunk desde el Markdown fuente y verifica que la concatenación sea idéntica antes de escribir `chunks.json` o habilitar embeddings.

Las tablas, párrafos, encabezados, marcadores de página y bloques de código cercados se mantienen como unidades indivisibles. La conversión PDF→Markdown también elimina un envoltorio exterior ` ```markdown ` o ` ```md ` cuando cubre toda la respuesta, preservando los bloques de código legítimos que estén dentro del documento.

## Embeddings y búsqueda semántica (OpenAI + Pinecone Serverless)

La etapa posterior a la validación de chunks genera embeddings con `text-embedding-3-small` (1536 dimensiones) y los indexa en Pinecone Serverless, namespace `documentos` por defecto. La consulta semántica reutiliza exactamente el mismo servicio, modelo y dimensión.

Agregar al `.env` (sin subirlo al repositorio):

```dotenv
OPENAI_API_KEY=...
OPENAI_EMBEDDING_MODEL=text-embedding-3-small
OPENAI_EMBEDDING_DIMENSION=1536
PINECONE_API_KEY=...
PINECONE_INDEX_NAME=nombre-del-indice
PINECONE_NAMESPACE=documents
PINECONE_UPSERT_BATCH_SIZE=100
EMBEDDING_BATCH_SIZE=100
```

El índice Pinecone Serverless debe existir previamente y estar creado con dimensión **1536** y una métrica compatible con similitud coseno (recomendado: `cosine`). La aplicación valida la dimensión al conectarse; no crea ni modifica índices automáticamente.

- **Ingesta:** después de generar y validar `chunks.json`, se ejecutan `embeddings` e `indexacion` automáticamente.
- **IDs:** cada vector usa SHA-256 de `document_id:chunk_index:content_hash`. Reprocesar el mismo documento y el mismo contenido genera el mismo ID; cambiar el contenido produce un ID distinto. Antes del upsert se eliminan los vectores anteriores del mismo `document_id` en ese namespace, evitando que queden chunks obsoletos cuando cambia la segmentación o disminuye su cantidad.
- **Metadatos:** `document_id`, `filename`, `page_start`, `page_end`, `chunk_index`, `chunk_id`, `content_hash` y `content`.
- **Búsqueda:** `POST /api/ingestion/search`, autenticado, con JSON `{"query":"texto","top_k":5,"filters":{"document_id":{"$eq":"..."}}}`. `filters` acepta filtros nativos de metadatos de Pinecone; `top_k` admite de 1 a 100.
- **Pruebas:** `pytest tests/test_vector_store.py -q`. Las pruebas usan dobles/mocks para OpenAI y Pinecone, no realizan llamadas externas ni requieren credenciales. La conexión real se valida al ejecutar la aplicación con las variables anteriores.

No se registran claves ni tokens. Los errores externos se registran con `logger.exception` y los mensajes expuestos al cliente no incluyen credenciales.

## Chat RAG (búsqueda y respuesta con evidencia)

El endpoint autenticado `POST /api/chat` recibe `question` y, opcionalmente, `top_k` (1–20; predeterminado 5). Genera el embedding con el mismo `text-embedding-3-small` de la ingesta (1536 dimensiones), consulta Pinecone en el mismo namespace configurado para la ingesta (`PINECONE_NAMESPACE`), descarta coincidencias por debajo de `RAG_MIN_SCORE` y arma un contexto limitado por `RAG_CONTEXT_MAX_CHARS`. El LLM recibe instrucciones explícitas para responder únicamente con ese contexto.

La respuesta contiene `answer`, `sources` (identificador del vector, documento, páginas, fragmento y score) y `evidence_status` (`sufficient` o `insufficient`). Si no hay coincidencias utilizables, la API informa que falta evidencia y no invoca al LLM, evitando que complete la respuesta con conocimiento externo.

Variables opcionales: `RAG_MIN_SCORE=0.25` y `RAG_CONTEXT_MAX_CHARS=18000`. Ajustá el umbral según la métrica y la distribución de scores de tu índice Pinecone.

## Persistencia de estado y continuidad conversacional (LangGraph + SQLite)

El grafo RAG se compila con `AsyncSqliteSaver` y un archivo SQLite local. La ruta se configura con `LANGGRAPH_CHECKPOINT_PATH` (por defecto `data/checkpoints/langgraph.sqlite3`). La aplicación abre el checkpointer durante su lifespan y lo cierra al apagar; si no puede inicializarse, la aplicación no inicia. Los fallos de lectura/escritura durante una consulta devuelven HTTP 503 y se registran en el log del servidor; no se continúa silenciosamente sin persistencia.

Cada conversación recibe un UUID (`conversation_id`). El navegador conserva ese identificador en `sessionStorage` y lo envía en los mensajes siguientes; **Limpiar chat** crea una conversación nueva. El backend valida que sea UUID y construye el `thread_id` combinándolo con el usuario autenticado (`usuario:uuid`). Así, dos cuentas no pueden acceder al mismo hilo aunque presenten el mismo UUID. Si no se envía identificador, el servidor crea uno nuevo. El mismo `thread_id` recupera el checkpoint anterior y agrega el nuevo turno.

El estado del grafo conserva la pregunta actual, parámetros de recuperación, historial acotado de hasta 10 intervenciones previas que el Analyst utiliza solo para resolver referencias conversacionales, documentos recuperados (incluido su contenido), fuentes/metadatos, análisis estructurado, validación, respuesta final, contadores, errores tipados y traza. El historial conversacional no se considera evidencia: toda afirmación debe seguir respaldada por fragmentos recuperados desde Pinecone. El estado no contiene clientes, embeddings de consulta ni credenciales/API keys.

### Qué persiste cada componente

1. **Pinecone:** conocimiento documental vectorizado, fragmentos y metadatos indexados. No guarda el estado de ejecución del grafo.
2. **Estado de LangGraph:** valores compartidos entre Supervisor, Retriever, Analyst y Validator mientras se ejecuta una consulta.
3. **Checkpointer:** snapshots/versiones de ese estado vinculados a `thread_id`; permite recuperar la ejecución y continuar el mismo hilo.
4. **Memoria conversacional:** turnos previos de usuario/asistente usados como contexto lingüístico entre preguntas. En esta implementación se guardan dentro del estado checkpointed y se limitan a las últimas 10 intervenciones que se envían al Analyst; no reemplazan la recuperación documental ni autorizan respuestas sin evidencia.

### Retención y eliminación

La retención es **indefinida hasta eliminación manual**: SQLite no aplica expiración automática en esta configuración. El archivo queda en `data/checkpoints/`, excluido de Git por la regla `data/` de `.gitignore`. Para eliminar todos los hilos/checkpoints, detené el servidor y borrá el archivo indicado por `LANGGRAPH_CHECKPOINT_PATH` (y sus archivos auxiliares `-wal`/`-shm`, si existen). Esto elimina también el historial conversacional guardado allí. No se guardan secretos; el contenido de documentos y conversaciones sí queda persistido localmente, por lo que el directorio debe protegerse con permisos del sistema operativo y copias de seguridad apropiadas.

### Verificación

`pytest tests/test_langgraph_checkpoint.py` verifica que dos invocaciones con el mismo `thread_id` recuperan el estado anterior, que otro `thread_id` permanece aislado y que el estado sobrevive al cierre y reapertura del checkpointer. No consume tokens ni requiere conexión a Pinecone/OpenAI.


## Compatibilidad SQLite de LangGraph

El proyecto fija `aiosqlite==0.21.0` porque la versión utilizada de
`langgraph-checkpoint-sqlite` todavía consulta `Connection.is_alive()`.
`aiosqlite 0.22.0` cambió la implementación de `Connection` y eliminó ese
método, lo que provoca `AttributeError: 'Connection' object has no attribute
'is_alive'` al iniciar el primer checkpoint. No actualices `aiosqlite` a 0.22.x
sin actualizar y verificar también la versión del paquete de checkpoint.

Si ya tenías el entorno virtual creado, aplicá la versión fijada con:

```powershell
python -m pip install --force-reinstall "aiosqlite==0.21.0"
python -m pip check
pytest tests/test_langgraph_checkpoint.py -v
pytest
```

`conversation_id` debe ser un UUID válido. Si se omite, el backend genera uno
nuevo; si se envía un valor mal formado, la API responde HTTP 422.
