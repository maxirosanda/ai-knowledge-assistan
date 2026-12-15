// Frontend bootstrap: verifies that the backend health endpoint responds.

async function checkHealth() {
  const statusElement = document.getElementById("health-status");
  try {
    const response = await fetch("/health", { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const health = await response.json();
    statusElement.textContent = `${health.application} · servidor operativo`;
  } catch {
    statusElement.textContent = "No se pudo verificar el estado del servidor";
  }
}

checkHealth();
