const KEY = import.meta.env.VITE_API_KEY || localStorage.getItem("docintel_api_key") || "";
const headers = () => (KEY ? { "X-API-Key": KEY } : {});

async function req(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { ...headers(), ...(opts.headers || {}) } });
  if (!res.ok) {
    let msg = res.statusText;
    try { const j = await res.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {}
    throw new Error(`${res.status}: ${msg}`);
  }
  return res.json();
}
const json = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const qs = (o) => new URLSearchParams(Object.entries(o).filter(([, v]) => v !== "" && v != null)).toString();

export const api = {
  upload: (files) => { const f = new FormData(); files.forEach((x) => f.append("files", x)); return req("/api/documents", { method: "POST", body: f }); },
  documents: (p = {}) => req(`/api/documents?${qs({ limit: 200, ...p })}`),
  document: (id) => req(`/api/documents/${id}`),
  text: (id) => req(`/api/documents/${id}/text`),
  reprocess: (id) => req(`/api/documents/${id}/reprocess`, { method: "POST" }),
  reprocessFailed: () => req(`/api/documents/reprocess-failed`, { method: "POST" }),
  remove: (id) => req(`/api/documents/${id}`, { method: "DELETE" }),
  correct: (id, body) => req(`/api/invoices/${id}`, json("PATCH", body)),
  approve: (id) => req(`/api/invoices/${id}/approve`, { method: "POST" }),
  review: () => req(`/api/review-queue`),
  search: (p) => req(`/api/search?${qs(p)}`),
  reconcile: (ids) => req(`/api/reconcile`, json("POST", { document_ids: ids })),
  stats: () => req(`/api/stats`),
  async openFile(id) {
    const r = await fetch(`/api/documents/${id}/file`, { headers: headers() });
    if (!r.ok) throw new Error("File not available");
    window.open(URL.createObjectURL(await r.blob()), "_blank");
  },
};
