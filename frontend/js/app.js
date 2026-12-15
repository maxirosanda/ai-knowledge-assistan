// Session is held only in an HttpOnly cookie. Never persist credentials or tokens in JS storage.
const loginPanel = document.getElementById('login-panel');
const appPanel = document.getElementById('app-panel');
const loadingStatus = document.getElementById('loading-status');
const loginForm = document.getElementById('login-form');
const loginError = document.getElementById('login-error');

function showLogin(message = '') {
  appPanel.hidden = true;
  loginPanel.hidden = false;
  loadingStatus.hidden = true;
  loginError.textContent = message;
}
function showApp(user) {
  loginPanel.hidden = true;
  appPanel.hidden = false;
  loadingStatus.hidden = true;
  document.getElementById('session-user').textContent = `${user.username} · ${user.role}`;
  document.getElementById('role-description').textContent = user.role === 'editor'
    ? 'Tenés permisos para administrar documentos y realizar operaciones de escritura.'
    : 'Tenés permisos de consulta. Las operaciones de edición están deshabilitadas.';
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
