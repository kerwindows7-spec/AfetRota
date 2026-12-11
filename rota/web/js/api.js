// Talks to the local Python service.
export const token = new URLSearchParams(location.search).get("token") || "";

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(path, { ...options, headers: { "X-Token": token, ...options.headers } });
  } catch {
    throw new Error("Programla bağlantı koptu. AfetRota’yı yeniden başlatın.");
  }
  if (!response.ok) {
    let message = `İstek başarısız (${response.status})`;
    try { message = (await response.json()).error || message; } catch { /* keep default */ }
    throw new Error(message);
  }
  return response;
}

export const get = async (path) => (await request(`/api/${path}`)).json();

export const post = async (action, data = {}) => (await request(`/api/${action}`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(data),
})).json();

export const roads = async (slug) =>
  (await request(`/api/roads?slug=${encodeURIComponent(slug)}`)).arrayBuffer();

export const riskLayer = async (slug, layer) =>
  (await request(`/api/risk?slug=${encodeURIComponent(slug)}&layer=${layer}`)).arrayBuffer();

/** Let the user choose a file. Returns an id the service understands, or null. */
export async function pickFile(kind, accept) {
  const reply = await post("pick-file", { kind });
  if (reply.cancelled) return null;
  if (reply.file) return reply.file;
  const file = await new Promise((resolve) => {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = accept;
    input.id = "file-input";
    input.hidden = true;
    input.addEventListener("change", () => { resolve(input.files[0] || null); input.remove(); });
    input.addEventListener("cancel", () => { resolve(null); input.remove(); });
    document.body.append(input);
    input.click();
  });
  if (!file) return null;
  const response = await request(`/api/upload?kind=${kind}`, { method: "POST", body: file });
  return (await response.json()).file;
}

/** Save through a native dialog, or as a browser download. Returns the file name. */
export async function exportFile(data) {
  const reply = await post("export", data);
  if (reply.cancelled) return null;
  if (reply.download) {
    const link = document.createElement("a");
    link.href = `/download/${reply.download}?t=${encodeURIComponent(token)}`;
    link.download = reply.name;
    link.click();
    return reply.name;
  }
  return reply.saved;
}

/** Follow the running background task until it ends. */
export async function follow(taskId, onUpdate) {
  for (;;) {
    const status = await get("task");
    if (status.id !== taskId) throw new Error("İşlem durumu kayboldu.");
    onUpdate(status);
    if (status.state === "done") return status.result;
    if (status.state !== "running") {
      const error = new Error(status.error || "İşlem tamamlanamadı.");
      error.cancelled = status.state === "cancelled";
      throw error;
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
}
