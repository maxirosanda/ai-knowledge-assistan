# Supervisor y grafo RAG con LangGraph

## Flujo

```text
START -> Supervisor --retrieve--> Retriever -> Analyst -> Validator -> Supervisor
                 |                                         |
                 +--finish/abstain--> Finalizer -> END <---+
```

El grafo se construye en `app/agents/supervisor.py` con `StateGraph(RAGState)`. Las rutas condicionales del Supervisor solo permiten `retrieve`, `finish` y `abstain`. Los nodos especialistas reutilizan el `RAGService` inyectado: no crean clientes OpenAI, embeddings ni conexiones Pinecone.

## Decisiones y límites

- Primera ejecución: solicita recuperación y aumenta `iteration_count`.
- Validator aprobado: finaliza con `AnalysisResult.draft_answer`.
- Validator solicita evidencia: recupera nuevamente si quedan iteraciones.
- Evidencia agotada o Validator rechaza: finaliza con abstención.
- Errores de nodos: registra un error seguro y se abstiene; nunca publica un borrador no validado.
- `NO_EVIDENCE` y `EMPTY_EVIDENCE_CONTEXT` son señales de evidencia insuficiente, no fallos técnicos: permiten otra recuperación dentro del límite.
- El límite se configura con `RAG_AGENT_MAX_ITERATIONS` (1 a 5; default 2). Además, `/api/chat` establece un `recursion_limit` de LangGraph proporcional al máximo para evitar ciclos infinitos.

No existe un nodo de revisión separado en este flujo. Si Validator pide `needs_revision`, el Supervisor se abstiene en lugar de inventar una ruta o repetir Analyst indefinidamente.

## Endpoint y fallback

`POST /api/chat` usa el grafo cuando `RAG_AGENT_ENABLED=true`. Devuelve `answer`, `sources`, `evidence_status` y `trace`. Si falla la ejecución o compilación del grafo, registra el error en servidor y ejecuta el `RAGService.answer()` tradicional. Si un especialista falla dentro del grafo, se devuelve abstención segura; no se saltea la validación recurriendo al RAG tradicional.

Las respuestas del RAG tradicional mantienen compatibilidad; `trace` queda vacío.

## Variables

```dotenv
RAG_AGENT_ENABLED=true
RAG_AGENT_MAX_ITERATIONS=2
```

## Trazabilidad

`trace` registra la decisión de Supervisor, cada nodo especialista con su número de iteración y el resultado del finalizador. `errors` acumula errores tipados sin excepciones crudas, credenciales ni mensajes sensibles del proveedor.

## Pruebas

`tests/test_agent_nodes.py` cubre ruta normal, segunda recuperación, primera recuperación sin evidencia, límite de iteraciones, error de nodo, integridad de fuentes y validación estructurada. La suite del endpoint conserva pruebas de compatibilidad del RAG tradicional.
