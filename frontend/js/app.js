// Session is held only in an HttpOnly cookie. Never persist credentials or tokens in JS storage.
const loginPanel = document.getElementById('login-panel');
const appPanel = document.getElementById('app-panel');
const loadingStatus = document.getElementById('loading-status');
const loginForm = document.getElementById('login-form');
const loginError = document.getElementById('login-error');
let documentsPoll = null;

function showLogin(message = '') {
  if (documentsPoll) { clearInterval(documentsPoll); documentsPoll = null; }
  appPanel.hidden = true;
  document.getElementById('chat-panel').hidden = true;
  loginPanel.hidden = false;
  loadingStatus.hidden = true;
  loginError.textContent = message;
}
let currentUserRole = 'lector';
function showApp(user) {
  currentUserRole = user.role;
  loginPanel.hidden = true;
  appPanel.hidden = false;
  loadingStatus.hidden = true;
  document.getElementById('session-user').textContent = `${user.username} · ${user.role}`;
  document.getElementById('role-description').textContent = user.role === 'editor'
    ? 'Tenés permisos para administrar documentos y realizar operaciones de escritura.'
    : 'Tenés permisos de consulta. Las operaciones de edición están deshabilitadas.';
  document.getElementById('chat-panel').hidden = false;
  document.getElementById('documents-panel').hidden = false;
  document.getElementById('upload-form').hidden = user.role !== 'editor';
  loadIngestionCapabilities();
  loadDocuments();
}
async function request(url, options = {}) {
  return fetch(url, { credentials: 'same-origin', ...options, headers: { Accept: 'application/json', ...(options.headers || {}) } });
}
async function checkSession() {
  try {
    const response = await request('/api/auth/me');
    if (response.ok) {
      const data = await response.json();
      showApp(data.user);
    } else if (response.status === 401) showLogin();
    else showLogin('No se pudo verificar la sesión. Intentá nuevamente.');
  } catch { showLogin('No se pudo conectar con el servidor.'); }
}
loginForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  loginError.textContent = '';
  const button = loginForm.querySelector('button');
  button.disabled = true;
  try {
    const response = await request('/api/auth/login', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: loginForm.username.value, password: loginForm.password.value })
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || 'No se pudo iniciar sesión.');
    loginForm.reset();
    showApp(data.user);
  } catch (error) { loginError.textContent = error.message || 'Error de conexión.'; }
  finally { button.disabled = false; }
});
document.getElementById('logout-button').addEventListener('click', async () => {
  try {
    const response = await request('/api/auth/logout', { method: 'POST' });
    if (!response.ok) throw new Error();
    showLogin('Sesión cerrada.');
  } catch { document.getElementById('session-message').textContent = 'No se pudo cerrar la sesión. Recargá la página.'; }
});
checkSession();


// El UUID identifica el thread; el estado real de la conversación vive en SQLite del servidor.
let activeConversationId = sessionStorage.getItem("aka_conversation_id") || null;
const chatForm = document.getElementById('chat-form');
const chatQuestion = document.getElementById('chat-question');
const chatMessages = document.getElementById('chat-messages');
const chatSend = document.getElementById('chat-send');
const chatConnection = document.getElementById('chat-connection');
const chatEmpty = document.getElementById('chat-empty');
const flowStatus = document.getElementById('flow-status');
const flowTrace = document.getElementById('flow-trace');
const flowNodeLabels = {
  supervisor: 'Supervisor: decide el siguiente paso', retriever: 'Retriever: busca fragmentos en Pinecone',
  analyst: 'Analyst: construye un borrador con evidencia', validator: 'Validator: verifica afirmaciones y fuentes',
  finalizer: 'Finalizer: prepara respuesta y fuentes'
};
function updateFlow(trace = [], mode = 'idle') {
  const nodes = [...document.querySelectorAll('.flow-node')];
  nodes.forEach((node) => { node.classList.remove('is-done', 'is-current', 'is-error'); node.querySelector('em').textContent = 'Pendiente'; });
  flowTrace.replaceChildren();
  if (mode === 'idle' || !trace.length) {
    flowStatus.className = 'flow-status';
    flowStatus.textContent = mode === 'busy' ? 'Consulta en proceso; esperando la traza del servidor…' : mode === 'unavailable' ? 'Respuesta recibida sin traza detallada (flujo RAG tradicional o fallback)' : 'Esperando tu primera consulta';
    const li = document.createElement('li'); li.textContent = mode === 'unavailable' ? 'El endpoint no devolvió eventos LangGraph para esta ejecución.' : 'Los pasos aparecerán cuando el servidor devuelva la traza.'; flowTrace.append(li);
    return;
  }
  const visited = new Set();
  const events = [];
  trace.forEach((entry) => {
    const raw = String(entry);
    const match = raw.match(/^([a-z_]+)(?:\[(\d+)\])?/i);
    if (!match) return;
    const name = match[1].toLowerCase();
    if (name in flowNodeLabels) visited.add(name);
    else if (name === 'supervisor') visited.add('supervisor-return');
    events.push(raw.replace(/^[a-z_]+/i, (key) => flowNodeLabels[key.toLowerCase()] || key));
  });
  nodes.forEach((node) => {
    const key = node.dataset.node;
    const executed = visited.has(key) || (key === 'supervisor-return' && trace.some((item) => String(item).startsWith('supervisor[') && !String(item).includes(': retrieve')));
    if (executed) { node.classList.add('is-done'); node.querySelector('em').textContent = 'Ejecutado'; }
  });
  trace.forEach((entry) => { const li = document.createElement('li'); li.textContent = String(entry); flowTrace.append(li); });
  const abstained = trace.some((entry) => /abstain|abstención/i.test(String(entry)));
  flowStatus.className = `flow-status ${abstained ? 'is-error' : 'is-done'}`;
  flowStatus.textContent = abstained ? 'Flujo finalizado con abstención segura' : 'Flujo ejecutado · traza recibida del servidor';
}

function scrollChatToBottom() {
  chatMessages.scrollTop = chatMessages.scrollHeight;
}
function addChatMessage(role, text, meta = '') {
  chatEmpty?.remove();
  const article = document.createElement('article');
  article.className = `chat-message ${role}`;
  const header = document.createElement('div');
  header.className = 'chat-message-header';
  header.textContent = role === 'user' ? 'Vos' : 'Asistente IA';
  const body = document.createElement('div');
  body.className = 'chat-message-body';
  body.textContent = text;
  article.append(header, body);
  if (meta) {
    const footer = document.createElement('div');
    footer.className = 'chat-message-meta';
    footer.textContent = meta;
    article.append(footer);
  }
  chatMessages.append(article);
  scrollChatToBottom();
  return article;
}
function setChatBusy(busy) {
  chatSend.disabled = busy;
  chatQuestion.disabled = busy;
  chatSend.querySelector('span:first-child').textContent = busy ? 'Pensando…' : 'Enviar';
  if (busy) { chatConnection.innerHTML = '<span class="status-dot busy-dot"></span> La IA está respondiendo'; updateFlow([], 'busy'); }
}
chatForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  const question = chatQuestion.value.trim();
  if (!question || chatSend.disabled) return;
  addChatMessage('user', question);
  chatQuestion.value = '';
  setChatBusy(true);
  const pending = addChatMessage('assistant pending', 'Estoy preparando la respuesta…');
  try {
    const response = await request('/api/chat', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Origin': window.location.origin
      },
      body: JSON.stringify({ question, ...(activeConversationId ? { conversation_id: activeConversationId } : {}) })
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const messages = {
        401: 'Tu sesión expiró. Volvé a iniciar sesión.',
        403: 'No tenés permiso para usar el chat o la solicitud fue rechazada.',
        429: 'Se alcanzó el límite de solicitudes. Esperá un momento y probá nuevamente.',
        503: 'El servicio de IA no está disponible. Revisá la configuración del servidor y OPENAI_API_KEY.'
      };
      throw new Error(data.detail || messages[response.status] || `No se pudo obtener respuesta (HTTP ${response.status}).`);
    }
    pending.classList.remove('pending');
    if (data.conversation_id) {
      activeConversationId = data.conversation_id;
      sessionStorage.setItem("aka_conversation_id", activeConversationId);
    }
    updateFlow(Array.isArray(data.trace) && data.trace.length ? data.trace : [], data.trace?.length ? 'complete' : 'unavailable');
    pending.querySelector('.chat-message-body').textContent = data.answer || 'El modelo devolvió una respuesta vacía.';
    const meta = document.createElement('div');
    meta.className = 'chat-message-meta';
    meta.textContent = data.evidence_status === 'sufficient'
      ? `Evidencia suficiente · ${data.sources?.length || 0} fuente(s)`
      : 'Evidencia insuficiente';
    pending.append(meta);
    if (Array.isArray(data.sources) && data.sources.length) {
      const sourceList = document.createElement('ul');
      sourceList.className = 'chat-sources';
      data.sources.forEach((source) => {
        const item = document.createElement('li');
        const pages = source.page_start == null ? '' : source.page_end == null || source.page_end === source.page_start
          ? ` · pág. ${source.page_start}` : ` · págs. ${source.page_start}-${source.page_end}`;
        item.textContent = `${source.filename}${pages} · fragmento ${source.chunk_index ?? 's/d'}`;
        sourceList.append(item);
      });
      pending.append(sourceList);
    }
    chatConnection.innerHTML = '<span class="status-dot"></span> Respuesta recibida';
  } catch (error) {
    pending.classList.remove('pending');
    pending.classList.add('failed');
    flowStatus.className = 'flow-status is-error';
    flowStatus.textContent = 'No se recibió una traza de ejecución válida';
    pending.querySelector('.chat-message-header').textContent = 'No se pudo completar';
    pending.querySelector('.chat-message-body').textContent = error.message || 'Error de conexión con el servidor.';
    chatConnection.innerHTML = '<span class="status-dot error-dot"></span> Revisar conexión';
  } finally {
    setChatBusy(false);
    chatQuestion.focus();
    scrollChatToBottom();
  }
});
chatQuestion.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault();
    chatForm.requestSubmit();
  }
});
document.getElementById('chat-clear').addEventListener('click', () => {
  activeConversationId = null;
  sessionStorage.removeItem('aka_conversation_id');
  chatMessages.replaceChildren();
  updateFlow([], 'idle');
  const empty = document.createElement('div');
  empty.className = 'chat-empty';
  const strong = document.createElement('strong');
  strong.textContent = '¿Qué querés preguntarle a la IA?';
  const hint = document.createElement('span');
  hint.textContent = 'Por ejemplo: “Explicame la ley de Ohm con un ejemplo”.';
  const icon = document.createElement('span');
  icon.className = 'chat-empty-icon';
  icon.textContent = '✳';
  empty.append(icon, strong, hint);
  chatMessages.append(empty);
  chatQuestion.focus();
});


// Gestión documental: carga, listado, seguimiento y detalle de cada ingesta.
const uploadForm = document.getElementById('upload-form');
const fileInput = document.getElementById('document-files');
const uploadSubmit = document.getElementById('upload-submit');
const selectedFiles = document.getElementById('selected-files');
const uploadFeedback = document.getElementById('upload-feedback');
const documentsList = document.getElementById('documents-list');
const documentDetail = document.getElementById('document-detail');
let selectedDocumentFiles = [];
let selectedDocumentId = null;
const autoConversionStarted = new Set();
const stageLabels = {
  validacion: 'Validación del archivo', division: 'División en fragmentos',
  conversion_markdown: 'Conversión a Markdown', consolidacion: 'Consolidación',
  chunking_semantico: 'Chunking semántico', validacion_contenido: 'Validación del contenido',
  embeddings: 'Generación de embeddings', indexacion: 'Indexación vectorial'
};
const statusLabels = { pendiente: 'Pendiente', procesando: 'Procesando', completado: 'Completado', fallido: 'Fallido' };

async function loadIngestionCapabilities() {
  const warning = document.getElementById('ilovepdf-warning');
  const message = document.getElementById('ilovepdf-warning-message');
  try {
    const response = await request('/api/ingestion/capabilities');
    if (!response.ok) throw new Error('No se pudo verificar la configuración de ingesta.');
    const data = await response.json();
    warning.hidden = Boolean(data.ilovepdf_configured);
    if (!data.ilovepdf_configured) {
      message.textContent = data.message || 'Falta configurar ILOVEPDF_SECRET_KEY en el archivo .env. Los PDF extensos no podrán dividirse. Los PDF de hasta 3 páginas y los TXT siguen disponibles.';
    }
  } catch (error) {
    warning.hidden = false;
    message.textContent = error.message || 'No se pudo verificar si iLovePDF está configurado.';
  }
}

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
function formatDate(value) {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('es-AR', { dateStyle: 'short', timeStyle: 'short' });
}
function createStatus(status) {
  const badge = document.createElement('span');
  badge.className = `status-pill status-${status || 'pendiente'}`;
  badge.textContent = statusLabels[status] || status || 'Sin estado';
  return badge;
}
function renderSelectedFiles() {
  selectedFiles.replaceChildren();
  selectedDocumentFiles.forEach((file, index) => {
    const item = document.createElement('div');
    item.className = 'selected-file';
    const name = document.createElement('span');
    name.textContent = `${file.name} · ${formatBytes(file.size)}`;
    const remove = document.createElement('button');
    remove.type = 'button'; remove.className = 'remove-file'; remove.textContent = '×';
    remove.setAttribute('aria-label', `Quitar ${file.name}`);
    remove.addEventListener('click', () => {
      selectedDocumentFiles.splice(index, 1);
      renderSelectedFiles();
    });
    item.append(name, remove); selectedFiles.append(item);
  });
  uploadSubmit.disabled = selectedDocumentFiles.length === 0;
}
function acceptFiles(files) {
  const valid = Array.from(files).filter(file => /\.(pdf|txt)$/i.test(file.name));
  const rejected = files.length - valid.length;
  const key = file => `${file.name.toLocaleLowerCase()}::${file.size}::${file.lastModified}`;
  const seen = new Set(selectedDocumentFiles.map(key));
  const accepted = valid.filter(file => {
    const fingerprint = key(file);
    if (seen.has(fingerprint)) return false;
    seen.add(fingerprint);
    return true;
  });
  const duplicates = valid.length - accepted.length;
  selectedDocumentFiles = [...selectedDocumentFiles, ...accepted];
  renderSelectedFiles();
  const messages = [];
  if (rejected) messages.push(`${rejected} archivo(s) ignorado(s): solo se admite PDF o TXT.`);
  if (duplicates) messages.push(`${duplicates} archivo(s) duplicado(s) no agregado(s).`);
  uploadFeedback.textContent = messages.join(' ');
}
document.getElementById('choose-files').addEventListener('click', () => fileInput.click());
fileInput.addEventListener('change', () => { acceptFiles(fileInput.files); fileInput.value = ''; });
const uploadZone = document.querySelector('.upload-zone');
['dragenter', 'dragover'].forEach(type => uploadZone.addEventListener(type, event => {
  event.preventDefault(); uploadZone.classList.add('drag-over');
}));
['dragleave', 'drop'].forEach(type => uploadZone.addEventListener(type, event => {
  event.preventDefault(); uploadZone.classList.remove('drag-over');
}));
uploadZone.addEventListener('drop', event => acceptFiles(event.dataTransfer.files));

uploadForm.addEventListener('submit', async event => {
  event.preventDefault();
  if (!selectedDocumentFiles.length || uploadSubmit.disabled) return;
  const queue = [...selectedDocumentFiles];
  uploadSubmit.disabled = true;
  document.getElementById('choose-files').disabled = true;
  let uploaded = 0;
  const errors = [];
  for (const file of queue) {
    uploadSubmit.textContent = `Subiendo ${uploaded + 1}/${queue.length}…`;
    const body = new FormData(); body.append('file', file);
    try {
      const response = await request('/api/ingestion', { method: 'POST', body });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = data.detail;
        throw new Error(typeof detail === 'string' ? detail : detail?.message || `Error HTTP ${response.status}`);
      }
      if (data.document?.document_id) selectedDocumentId = data.document.document_id;
      uploaded++;
      const failedStage = (data.state?.stages || []).find(stage => stage.status === 'fallido');
      if (failedStage) {
        const message = failedStage.error?.message || `Falló la etapa ${stageLabels[failedStage.stage] || failedStage.stage}.`;
        errors.push(`${file.name}: ${message}`);
      }
    } catch (error) { errors.push(`${file.name}: ${error.message}`); }
  }
  selectedDocumentFiles = [];
  renderSelectedFiles();
  uploadSubmit.textContent = 'Subir documentos';
  document.getElementById('choose-files').disabled = false;
  uploadFeedback.textContent = `${uploaded} de ${queue.length} archivo(s) procesado(s).${errors.length ? ' Atención: ' + errors.join(' · ') : ''}`;
  uploadFeedback.classList.toggle('has-error', errors.length > 0);
  await loadDocuments();
  if (selectedDocumentId && errors.length) await loadDocumentDetail(selectedDocumentId);
});

function renderDocumentCard(item) {
  const doc = item.document;
  const state = item.state || {};
  const card = document.createElement('article');
  card.className = 'document-card';
  const top = document.createElement('div'); top.className = 'document-card-top';
  const fileIcon = document.createElement('span'); fileIcon.className = 'file-icon';
  fileIcon.textContent = doc.document_type === 'pdf' ? 'PDF' : 'TXT';
  const titleWrap = document.createElement('div'); titleWrap.className = 'document-title-wrap';
  const title = document.createElement('strong'); title.textContent = doc.filename;
  const meta = document.createElement('span');
  meta.textContent = `${formatBytes(doc.size_bytes)} · ${doc.page_count ? `${doc.page_count} páginas · ` : ''}${state.total_fragments || 1} fragmento(s)`;
  titleWrap.append(title, meta);
  top.append(fileIcon, titleWrap, createStatus(state.status || doc.status));
  const progress = document.createElement('div'); progress.className = 'progress-track';
  const progressBar = document.createElement('span');
  const stages = state.stages || [];
  const done = stages.filter(stage => stage.status === 'completado').length;
  progressBar.style.width = `${stages.length ? (done / stages.length) * 100 : 0}%`;
  progress.append(progressBar);
  const footer = document.createElement('div'); footer.className = 'document-card-footer';
  const date = document.createElement('span'); date.textContent = `Cargado ${formatDate(doc.created_at)}`;
  const detail = document.createElement('button'); detail.type = 'button'; detail.className = 'detail-button'; detail.textContent = 'Ver estado →';
  detail.addEventListener('click', () => loadDocumentDetail(doc.document_id));
  footer.append(date, detail);
  card.append(top, progress, footer);
  return card;
}
async function loadDocuments() {
  if (appPanel.hidden) return;
  try {
    const response = await request('/api/ingestion');
    if (!response.ok) {
      if (response.status === 401) throw new Error('La sesión expiró. Iniciá sesión nuevamente.');
      throw new Error(`No se pudo cargar el listado (HTTP ${response.status}).`);
    }
    const data = await response.json();
    document.getElementById('documents-total').textContent = data.total ?? data.items?.length ?? 0;
    documentsList.replaceChildren();
    if (!data.items?.length) {
      const empty = document.createElement('div'); empty.className = 'documents-empty';
      empty.textContent = 'Todavía no cargaste documentos. Cuando subas un PDF o TXT, va a aparecer acá.';
      documentsList.append(empty);
    } else {
      data.items.forEach(item => documentsList.append(renderDocumentCard(item)));
    }
    document.getElementById('last-updated').textContent = `Actualizado ${new Date().toLocaleTimeString('es-AR')}`;
    if (selectedDocumentId) await loadDocumentDetail(selectedDocumentId, false);
  } catch (error) {
    documentsList.replaceChildren();
    const message = document.createElement('p'); message.className = 'error'; message.textContent = error.message;
    documentsList.append(message);
  }
}
async function loadDocumentDetail(documentId, scroll = true) {
  try {
    const [docResponse, eventResponse] = await Promise.all([
      request(`/api/ingestion/${encodeURIComponent(documentId)}`),
      request(`/api/ingestion/${encodeURIComponent(documentId)}/events`)
    ]);
    if (!docResponse.ok) throw new Error('No se pudo recuperar el estado del documento.');
    const item = await docResponse.json();
    const events = eventResponse.ok ? await eventResponse.json() : [];
    selectedDocumentId = documentId;
    documentDetail.hidden = false;
    document.getElementById('detail-filename').textContent = item.document.filename;
    const summary = document.getElementById('detail-summary'); summary.replaceChildren();
    summary.append(createStatus(item.state.status));
    const current = document.createElement('span');
    const currentStage = item.state.current_stage;
    const conversionState = (item.state.stages || []).find(stage => stage.stage === 'conversion_markdown');
    const splitState = (item.state.stages || []).find(stage => stage.stage === 'division');
    current.textContent = currentStage
      ? `Etapa actual: ${stageLabels[currentStage] || currentStage}`
      : conversionState?.status === 'fallido'
        ? 'Etapa actual: conversión detenida por un error'
        : conversionState?.status === 'completado'
          ? 'Etapa actual: conversión terminada; esperando la siguiente etapa'
          : splitState?.status === 'completado'
            ? 'Etapa actual: listo para convertir a Markdown'
            : 'Etapa actual: pendiente de procesamiento';
    const counts = document.createElement('span');
    counts.textContent = `${item.state.completed_fragments || 0}/${item.state.total_fragments || 0} fragmentos completados`;
    summary.append(current, counts);
    const stageContainer = document.getElementById('detail-stages'); stageContainer.replaceChildren();
    (item.state.stages || []).forEach(stage => {
      const row = document.createElement('div'); row.className = 'stage-row';
      const name = document.createElement('span'); name.textContent = stageLabels[stage.stage] || stage.stage;
      const right = document.createElement('div'); right.className = 'stage-state';
      const attempts = document.createElement('small'); attempts.textContent = stage.attempts ? `${stage.attempts} intento(s)` : '';
      right.append(attempts, createStatus(stage.status)); row.append(name, right); stageContainer.append(row);
      if (stage.error?.message) {
        const error = document.createElement('p'); error.className = 'stage-error'; error.textContent = stage.error.message; stageContainer.append(error);
      }
    });
    const conversionStage = (item.state.stages || []).find(stage => stage.stage === 'conversion_markdown');
    const conversionButton = document.getElementById('run-markdown-conversion');
    conversionButton.hidden = currentUserRole !== 'editor' || item.document.document_type !== 'pdf';
    conversionButton.disabled = conversionStage?.status === 'completado' || (item.state.stages || []).some(stage => stage.stage === 'division' && stage.status !== 'completado');
    conversionButton.textContent = conversionStage?.status === 'completado'
      ? 'Conversión completada'
      : conversionStage?.status === 'fallido'
        ? 'Reintentar conversión a Markdown'
        : 'Convertir fragmentos a Markdown';
    const conversionFeedback = document.getElementById('conversion-feedback');
    conversionFeedback.textContent = conversionStage?.status === 'fallido'
      ? (conversionStage.error?.message || 'La conversión falló sin devolver un detalle. Revisá los eventos del documento y los logs del servidor.')
      : conversionStage?.status === 'completado'
        ? 'Conversión completada. Consolidación y chunking siguen pendientes.'
        : '';
    const fragmentContainer = document.getElementById('detail-fragments'); fragmentContainer.replaceChildren();
    (item.fragments || []).forEach(fragment => {
      const row = document.createElement('div'); row.className = 'fragment-row';
      const label = document.createElement('span');
      label.textContent = `Fragmento ${fragment.order}${fragment.page_start ? ` · páginas ${fragment.page_start}–${fragment.page_end}` : ''}`;
      row.append(label, createStatus(fragment.status)); fragmentContainer.append(row);
    });
    const eventContainer = document.getElementById('detail-events'); eventContainer.replaceChildren();
    events.slice().reverse().forEach(event => {
      const row = document.createElement('div'); row.className = 'event-row';
      const message = document.createElement('span'); message.textContent = event.message;
      const date = document.createElement('time'); date.textContent = formatDate(event.created_at);
      row.append(message, date); eventContainer.append(row);
    });
    if (!events.length) { const empty = document.createElement('p'); empty.textContent = 'Todavía no hay eventos.'; eventContainer.append(empty); }
    // Existing documents that were split before this feature was installed also
    // start Markdown conversion automatically when their detail is opened.
    if (currentUserRole === 'editor' && item.document.document_type === 'pdf'
        && conversionStage?.status === 'pendiente' && splitState?.status === 'completado'
        && !autoConversionStarted.has(documentId)) {
      autoConversionStarted.add(documentId);
      conversionButton.click();
    }
    if (scroll) documentDetail.scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (error) { uploadFeedback.textContent = error.message; }
}
document.getElementById('refresh-documents').addEventListener('click', loadDocuments);
document.getElementById('run-markdown-conversion').addEventListener('click', async () => {
  if (!selectedDocumentId) return;
  const button = document.getElementById('run-markdown-conversion');
  const feedback = document.getElementById('conversion-feedback');
  button.disabled = true; button.textContent = 'Convirtiendo fragmentos…'; feedback.textContent = '';
  try {
    const response = await request(`/api/ingestion/${encodeURIComponent(selectedDocumentId)}/stages/markdown-conversion/run`, {
      method: 'POST', headers: { 'Origin': window.location.origin }
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : data.detail?.message || `Error HTTP ${response.status}`);
    const stage = (data.state?.stages || []).find(item => item.stage === 'conversion_markdown');
    if (stage?.status === 'fallido') throw new Error(stage.error?.message || 'La conversión no pudo completarse.');
    feedback.textContent = 'Conversión a Markdown completada. Las etapas siguientes permanecen pendientes.';
    await loadDocuments();
  } catch (error) {
    feedback.textContent = `No se pudo ejecutar la conversión: ${error.message || 'error desconocido'}. Revisá los eventos del documento y la consola del servidor.`;
  }
  finally { button.disabled = false; button.textContent = 'Convertir fragmentos a Markdown'; await loadDocumentDetail(selectedDocumentId, false); }
});
document.getElementById('close-detail').addEventListener('click', () => { documentDetail.hidden = true; selectedDocumentId = null; });

// Actualización periódica mientras la sesión está activa.
const originalShowApp = showApp;
showApp = function(user) {
  originalShowApp(user);
  if (documentsPoll) clearInterval(documentsPoll);
  documentsPoll = setInterval(loadDocuments, 5000);
};
