# Nodos especialistas RAG

Esta entrega incorpora los nodos Retriever, Analyst y Validator como funciones
asíncronas compatibles con LangGraph. No construye todavía `StateGraph`, rutas,
Supervisor, checkpointer ni modifica el endpoint `/api/chat`.

## Contrato

El estado compartido está definido en `app/agents/state.py` como `RAGState`
(`TypedDict`). Los objetos anidados (`RetrievedDocument`, `SourceReference`,
`AnalysisResult`, `ValidationResult` y `WorkflowError`) son modelos Pydantic.

Los nodos se crean mediante factories:

- `create_retriever_node(rag_service)`
- `create_analyst_node(rag_service)`
- `create_validator_node(rag_service)`

Cada factory devuelve una función `async (state) -> dict` que actualiza solo
los campos de su responsabilidad. En errores, el nodo agrega un registro seguro
a `errors`; ese campo usa el reducer `operator.add` en el estado.

## Dependencias reutilizadas

- Retriever usa `rag_service.retrieval.retrieve()` y
  `rag_service.context_builder.build()`.
- Analyst y Validator usan el mismo `rag_service.chat`.
- `OpenAIChatService.generate_structured()` utiliza el cliente OpenAI ya
  configurado y `chat.completions.parse()` con un modelo Pydantic. No crea otro
  cliente ni duplica autenticación, selección de modelo o transporte.
- `ContextBuilder` incorpora el ID del vector en la etiqueta del contexto para
  que los modelos puedan citar únicamente IDs presentes.

## Ejemplo de composición manual para pruebas

```python
from app.agents.state import create_initial_state
from app.agents.nodes import (
    create_retriever_node,
    create_analyst_node,
    create_validator_node,
)
from app.services.rag_service import get_rag_service

rag = get_rag_service()
retriever = create_retriever_node(rag)
analyst = create_analyst_node(rag)
validator = create_validator_node(rag)

state = create_initial_state("¿Qué establece la ley de Ohm?", top_k=5)
state.update(await retriever(state))
state.update(await analyst(state))
state.update(await validator(state))

# Supervisor decidirá la ruta leyendo state["validation"].recommendation.
```

Este ejemplo muestra las firmas y el contrato; no es el grafo definitivo ni
incluye control de iteraciones.

## Salidas parciales

### Retriever

Éxito:

```python
{
    "retrieved_documents": [RetrievedDocument(...)],
    "sources": [SourceReference(...)],
}
```

Error:

```python
{
    "retrieved_documents": [],
    "sources": [],
    "errors": [WorkflowError(...)],
}
```

### Analyst

Éxito: `{"analysis": AnalysisResult(...)}`. Cada claim solo conserva IDs que
existen en `retrieved_documents`. Los IDs inventados por el modelo se descartan.

Sin evidencia o ante error, no se genera un análisis ficticio: se agrega un
`WorkflowError` seguro.

### Validator

Éxito: `{"validation": ValidationResult(...)}`. La recomendación del Supervisor
es una de:

- `respond`: el análisis puede pasar a finalización (o revisión de redacción si
  `status=needs_revision`).
- `retrieve`: falta evidencia para respaldar una o más afirmaciones.
- `abstain`: no corresponde responder con el material disponible.

El Validator filtra claim IDs y source IDs desconocidos. Además, una salida
`approved` se degrada a `needs_evidence/retrieve` si hay claims sin fuentes
reales o no validados. Una falla de validación nunca aprueba la respuesta.

## Pruebas

`tests/test_agent_nodes.py` contiene pruebas unitarias con recuperación y
respuestas estructuradas simuladas. No requiere conexión real con OpenAI ni
Pinecone. Se ejecuta junto con el resto de la suite mediante `pytest`.
