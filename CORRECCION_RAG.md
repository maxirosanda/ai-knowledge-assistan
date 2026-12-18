# Corrección del flujo RAG

## Causa corregida

La configuración del proyecto define `PINECONE_NAMESPACE=documents` y la ingesta utiliza
`settings.pinecone_namespace`. Sin embargo, el servicio RAG consultaba Pinecone con el
namespace fijo `documentos`. Por eso la ingesta podía guardar los vectores correctamente,
mientras que el chat buscaba en otro namespace y devolvía "Evidencia insuficiente".

## Cambios

- `app/services/rag_service.py`: la recuperación utiliza ahora `settings.pinecone_namespace`,
  igual que la ingesta.
- `app/services/openai_service.py`: el prompt de generación exige responder exclusivamente
  con el contexto, declarar cuando la evidencia no alcanza, no inventar páginas ni fuentes,
  y distinguir hechos de inferencias.
- `tests/test_rag_service.py`: se agregó una prueba de regresión para garantizar que RAG use
  el namespace configurado.
- `README.md`: se corrigió la documentación para referenciar `PINECONE_NAMESPACE`.

## Importante al instalar

Conservá tu archivo `.env` actual. Verificá que `PINECONE_NAMESPACE` tenga el mismo valor
que se usó al indexar los documentos. En el `.env` de este proyecto el valor configurado es
`documents`.

No hace falta volver a cargar ni reindexar los documentos si ya están en ese namespace.

## Verificación

La compilación sintáctica de los módulos se puede verificar localmente. La suite completa
no pudo ejecutarse en el entorno de preparación porque no está instalado el paquete `openai`;
ejecutala en el entorno virtual del proyecto con `pytest -q`.
