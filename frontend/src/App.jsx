import React, { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";

const TERMINAL = ["completed", "needs_review", "failed"];
const LABEL = { queued: "Queued", processing: "Processing", completed: "Completed", needs_review: "Needs review", failed: "Failed", ok: "OK", corrected: "Corrected", approved: "Approved" };
const FIELDS = [["invoice_number", "Invoice number"], ["invoice_date", "Invoice date"], ["supplier_name", "Supplier"], ["customer_name", "Customer"], ["subtotal", "Subtotal"], ["tax", "Tax"], ["total", "Total"], ["currency", "Currency"]];

const Pill = ({ s }) => <span className={`pill ${s}`}>{LABEL[s] || s}</span>;
const fmt = (n) => (n == null ? "—" : Number(n).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 4 }));
const ms = (v) => (v == null ? "—" : v < 1000 ? `${v} ms` : `${(v / 1000).toFixed(1)} s`);

function usePoll(fn, deps, interval = 1500, active = true) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const ref = useRef(fn);
  ref.current = fn;
  const load = useCallback(() => ref.current().then((d) => { setData(d); setError(null); return d; }).catch((e) => setError(e.message)), []);
  useEffect(() => {
    load();
    if (!active) return;
    const t = setInterval(load, interval);
    return () => clearInterval(t);
  }, [...deps, active]);
  return [data, error, load];
}

// Elapsed time describes the current stage, not a prediction of time remaining.
function JobProgress({ doc, compact = false, disconnected = false }) {
  const active = !TERMINAL.includes(doc.status);
  const [now, setNow] = useState(Date.now);
  const lastReply = useRef(Date.now());
  useEffect(() => { lastReply.current = Date.now(); }, [doc]);
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);
  const phase = doc.stage || doc.status;
  const percent = Math.max(0, Math.min(100, Number(doc.progress) || 0));
  const waiting = active && (phase === "invoice_extraction" || (phase === "text_extraction" && percent === 52));
  const stale = active && (disconnected || now - lastReply.current >= 10000);
  const iso = doc.updated_at || doc.created_at || "";
  const started = Date.parse(/(Z|[+-]\d\d:\d\d)$/i.test(iso) ? iso : iso + "Z");
  const seconds = Number.isFinite(started) ? Math.max(0, Math.floor((now - started) / 1000)) : null;
  const duration = seconds == null ? "" : seconds < 60 ? seconds + "s" :
    Math.floor(seconds / 60) + "m " + (seconds % 60) + "s";
  const heading = stale ? "Waiting for server" :
    waiting ? "Extracting invoice fields" :
    phase === "extraction" && percent >= 70 ? "Validating and saving" :
    phase.replaceAll("_", " ");
  return (
    <div>
      <div className={compact ? "bar sm" : "bar"} role="progressbar" aria-label={heading}
           aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}>
        <i style={{ width: percent + "%" }} className={doc.status} />
      </div>
      <small style={{color: stale ? "var(--err)" : "var(--ink)"}}>
        {heading} · {percent}%{active && !stale && duration && " · " + duration}
      </small>
      {active && !compact && (stale || waiting) && (
        <small style={{display:"block", marginTop:3, color:"var(--mute)"}}>
          {stale ? "Updates are delayed. Check the backend before uploading again." :
            seconds >= 300 ? "No stage change for 5 minutes. Check the backend log. A batch may take longer." :
            "Text is ready. Local extraction may take a few minutes."}
        </small>
      )}
    </div>
  );
}

/* ---------------------------------------------------------------- Upload */
function Upload({ go }) {
  const [tracked, setTracked] = useState([]); // accepted docs being watched
  const [rejected, setRejected] = useState([]);
  const [drag, setDrag] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const input = useRef();

  const send = async (files) => {
    if (!files.length) return;
    setBusy(true); setErr("");
    try {
      const r = await api.upload([...files]);
      setTracked((t) => [...r.accepted, ...t]);
      setRejected((x) => [...r.rejected, ...x]);
    } catch (e) { setErr(e.message); }
    setBusy(false);
  };
  const ids = tracked.map((d) => d.id).join(",");
  const [docs, pollError] = usePoll(() => api.documents({ limit: 500 }), [ids], 1200, tracked.length > 0);
  const live = Object.fromEntries((docs?.items || []).map((d) => [d.id, d]));

  return (
    <section>
      <h1>Upload documents</h1>
      <p className="lede">PDF, JPG, PNG, TIFF, XLSX, XLS and CSV. Scanned pages are read with OCR; spreadsheets are parsed by column.</p>
      <div className={`drop ${drag ? "over" : ""}`} onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); send(e.dataTransfer.files); }} onClick={() => input.current.click()}
        role="button" tabIndex={0} onKeyDown={(e) => e.key === "Enter" && input.current.click()}>
        <strong>{busy ? "Uploading…" : "Drop files here or choose files"}</strong>
        <span>Up to 100 MB each. Several files at once are fine.</span>
        <input ref={input} type="file" multiple hidden accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv" onChange={(e) => { send(e.target.files); e.target.value = ""; }} />
      </div>
      {err && <p className="alert error">{err}</p>}
      {tracked.length > 0 && pollError && (
        <p role="alert" className="alert error">Status unavailable. Retrying automatically. {pollError}</p>
      )}
      {rejected.length > 0 && (
        <div className="alert error"><strong>Not accepted</strong>
          <ul>{rejected.map((r, i) => <li key={i}>{r.filename}: {r.reason}</li>)}</ul></div>
      )}
      {tracked.length > 0 && (
        <table className="tbl"><thead><tr><th>File</th><th>Progress</th><th>Status</th><th></th></tr></thead><tbody>
          {tracked.map((t) => { const d = live[t.id] || t; return (
            <tr key={t.id}>
              <td>{d.filename}{t.duplicate_of && <span className="note"> identical file already uploaded</span>}</td>
              <td style={{ width: "34%" }}><JobProgress doc={d} disconnected={!!pollError} /></td>
              <td><Pill s={d.status} /></td>
              <td>{TERMINAL.includes(d.status) && <button className="link" onClick={() => go("doc", t.id)}>Open</button>}</td>
            </tr>); })}
        </tbody></table>
      )}
    </section>
  );
}

/* ---------------------------------------------------------------- Documents */
function Documents({ go }) {
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const [data, err, reload] = usePoll(() => api.documents({ status, q }), [status, q], 2000);
  const [stats] = usePoll(() => api.stats(), [], 4000);
  const failed = stats?.documents?.failed || 0;
  return (
    <section>
      <h1>Documents</h1>
      {stats && (
        <dl className="stats">
          <div><dt>Processed</dt><dd>{(stats.documents.completed || 0) + (stats.documents.needs_review || 0)}</dd></div>
          <div><dt>Waiting for review</dt><dd>{stats.invoices.needs_review || 0}</dd></div>
          <div><dt>Success rate</dt><dd>{stats.success_rate == null ? "—" : `${(stats.success_rate * 100).toFixed(1)}%`}</dd></div>
          <div><dt>Average time</dt><dd>{ms(stats.avg_processing_ms)}</dd></div>
          <div><dt>In queue</dt><dd>{stats.queue_depth}</dd></div>
        </dl>
      )}
      <div className="toolbar">
        <input placeholder="Filter by file name" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Filter by file name" />
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
          <option value="">All statuses</option>{Object.entries(LABEL).slice(0, 5).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        {failed > 0 && <button onClick={async () => { await api.reprocessFailed(); reload(); }}>Retry {failed} failed</button>}
      </div>
      {err && <p className="alert error">{err}</p>}
      {data && data.items.length === 0 && <p className="empty">No documents yet. <button className="link" onClick={() => go("upload")}>Upload the first one</button>.</p>}
      {data && data.items.length > 0 && (
        <table className="tbl"><thead><tr><th>File</th><th>Type</th><th>Pages</th><th>Invoices</th><th>Time</th><th>Status</th></tr></thead><tbody>
          {data.items.map((d) => (
            <tr key={d.id} className="row" onClick={() => go("doc", d.id)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && go("doc", d.id)}>
              <td>{d.filename}</td><td>{d.file_type}</td><td>{d.page_count || "—"}</td><td>{d.invoice_count}</td><td>{ms(d.processing_ms)}</td>
              <td>{TERMINAL.includes(d.status) ? <Pill s={d.status} /> : <JobProgress doc={d} compact disconnected={!!err} />}</td>
            </tr>))}
        </tbody></table>
      )}
    </section>
  );
}

/* ---------------------------------------------------------------- Invoice editor */
function InvoiceEditor({ inv, onSaved }) {
  const [form, setForm] = useState({});
  const [items, setItems] = useState(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  useEffect(() => { setForm({}); setItems(null); setMsg(""); }, [inv.id, inv.updated_at]);
  const val = (f) => (f in form ? form[f] : inv[f] ?? "");
  const lines = items ?? inv.line_items;
  const dirty = Object.keys(form).length > 0 || items !== null;
  const setLine = (i, k, v) => setItems(lines.map((l, j) => (j === i ? { ...l, [k]: v === "" ? null : k === "description" ? v : Number(v) } : l)));

  const save = async () => {
    setBusy(true); setMsg("");
    try {
      const body = { ...form };
      if (items) body.line_items = items.map(({ description, quantity, unit_price, amount }) => ({ description, quantity, unit_price, amount }));
      await api.correct(inv.id, body); setMsg("Saved"); onSaved();
    } catch (e) { setMsg(e.message); }
    setBusy(false);
  };
  const issues = inv.issues || [];
  return (
    <article className={`inv ${inv.status}`}>
      <header><h3>{inv.invoice_number || "No invoice number"}</h3><Pill s={inv.status} />
        <small>{inv.page_start ? `pages ${inv.page_start}–${inv.page_end}` : ""} {inv.extraction_method}</small></header>
      {issues.length > 0 && (
        <ul className="issues">{issues.map((x) => <li key={x.id} className={x.severity}><b>{x.severity === "error" ? "Error" : "Check"}</b> {x.message}</li>)}</ul>
      )}
      <div className="fields">
        {FIELDS.map(([f, label]) => {
          const m = inv.field_meta?.[f]; const c = m?.confidence;
          const bad = issues.some((x) => x.field === f);
          return (
            <label key={f} className={bad ? "bad" : ""}>
              <span>{label}{m && <em title={m.evidence || m.source} className={c < 0.6 ? "low" : ""}> {m.source === "manual" ? "edited" : `${Math.round(c * 100)}%`}</em>}</span>
              <input value={val(f)} placeholder="Not found" onChange={(e) => setForm({ ...form, [f]: e.target.value })} inputMode={["subtotal", "tax", "total"].includes(f) ? "decimal" : "text"} />
            </label>);
        })}
      </div>
      <table className="tbl lines"><thead><tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th></tr></thead><tbody>
        {lines.length === 0 && <tr><td colSpan="4" className="empty">No line items found</td></tr>}
        {lines.map((l, i) => (
          <tr key={i}>{["description", "quantity", "unit_price", "amount"].map((k) => (
            <td key={k}><input aria-label={k} value={l[k] ?? ""} onChange={(e) => setLine(i, k, e.target.value)} className={k === "description" ? "" : "num"} /></td>))}</tr>))}
      </tbody></table>
      <footer>
        <button className="primary" disabled={!dirty || busy} onClick={save}>Save corrections</button>
        <button disabled={busy || inv.status === "approved"} onClick={async () => { await api.approve(inv.id); onSaved(); }}>Approve as is</button>
        <small role="status">{msg}</small>
      </footer>
    </article>
  );
}

/* ---------------------------------------------------------------- Document detail */
function DocumentView({ id, go }) {
  const [doc, err, reload] = usePoll(() => api.document(id), [id], 1200, true);
  const [pages, setPages] = useState([]);
  const [actionError, setActionError] = useState("");
  const [restarting, setRestarting] = useState(false);
  const [pg, setPg] = useState(0);
  const finished = doc && TERMINAL.includes(doc.status);
  useEffect(() => { if (finished) api.text(id).then(setPages).catch(() => {}); }, [id, finished, doc?.processing_ms]);
  if (err) return <p className="alert error">{err}</p>;
  if (!doc) return <p>Loading…</p>;
  return (
    <section>
      <button className="link" onClick={() => go("documents")}>All documents</button>
      <h1>{doc.filename}</h1>
      <div className="meta">
        <Pill s={doc.status} /><span>{doc.file_type.toUpperCase()}</span><span>{doc.page_count} page(s)</span>
        <span>{doc.text_method ? `text via ${doc.text_method}` : ""}</span>
        {doc.ocr_confidence != null && <span>OCR confidence {doc.ocr_confidence}%</span>}<span>{ms(doc.processing_ms)}</span>
        <button className="link" onClick={() => api.openFile(id)}>View original</button>
        <button onClick={async () => {
          setActionError(""); setRestarting(true);
          try { await api.reprocess(id); await reload(); }
          catch (ex) { setActionError(ex.message); }
          finally { setRestarting(false); }
        }} disabled={!finished || restarting}>Reprocess</button>
        <button className="danger" onClick={async () => { if (confirm("Delete this document and its results?")) { await api.remove(id); go("documents"); } }}>Delete</button>
      </div>
      {!finished && <JobProgress doc={doc} />}
      {actionError && <p role="alert" className="alert error">{actionError}</p>}
      {doc.error && <p className="alert error"><strong>{doc.status === "failed" ? "Processing failed" : "Note"}</strong> {doc.error}</p>}
      <div className="split">
        <div>{finished && doc.invoices.map((i) => <InvoiceEditor key={i.id} inv={i} onSaved={reload} />)}
          {finished && doc.invoices.length === 0 && !doc.error && <p className="empty">No invoices found.</p>}</div>
        <aside className="source">
          <h2>Source text</h2>
          {pages.length > 1 && <select value={pg} onChange={(e) => setPg(+e.target.value)} aria-label="Page">
            {pages.map((p, i) => <option key={i} value={i}>{p.sheet_name ? `Sheet ${p.sheet_name}` : `Page ${p.page_no}`} ({p.method})</option>)}</select>}
          <pre>{finished ? pages[pg]?.text || (pages[pg]?.error ?? "Nothing read from this page.") : "Source text will appear after processing."}</pre>
          <h2>History</h2>
          <ol className="events">{doc.events.map((e, i) => <li key={i} className={e.status}><b>{e.stage}</b> {e.message} {e.duration_ms != null && <small>{ms(e.duration_ms)}</small>}</li>)}</ol>
        </aside>
      </div>
    </section>
  );
}

/* ---------------------------------------------------------------- Review queue */
function Review({ go }) {
  const [data, err] = usePoll(() => api.review(), [], 3000);
  return (
    <section>
      <h1>Review queue</h1>
      <p className="lede">Invoices with validation errors or low-confidence values. Open one to correct it or approve it.</p>
      {err && <p className="alert error">{err}</p>}
      {data?.items.length === 0 && <p className="empty">Nothing to review.</p>}
      {data?.items.map((i) => (
        <article key={i.id} className="inv needs_review click" onClick={() => go("doc", i.document_id)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && go("doc", i.document_id)}>
          <header><h3>{i.invoice_number || "No invoice number"}</h3><span>{i.supplier_name || "Unknown supplier"}</span><span className="grow" /><b>{i.total != null ? `${fmt(i.total)} ${i.currency || ""}` : "—"}</b></header>
          <small>{i.filename}</small>
          <ul className="issues">{i.issues.slice(0, 4).map((x) => <li key={x.id} className={x.severity}>{x.message}</li>)}</ul>
        </article>))}
    </section>
  );
}

/* ---------------------------------------------------------------- Search */
function Search({ go }) {
  const [p, setP] = useState({ q: "", mode: "hybrid", supplier: "", customer: "", currency: "", date_from: "", date_to: "", min_total: "", max_total: "", needs_review: "" });
  const [res, setRes] = useState(null);
  const [err, setErr] = useState("");
  const run = async (e) => { e?.preventDefault(); setErr(""); try { setRes((await api.search(p)).results); } catch (x) { setErr(x.message); } };
  const set = (k) => (e) => setP({ ...p, [k]: e.target.value });
  return (
    <section>
      <h1>Search</h1>
      <form className="searchbox" onSubmit={run}>
        <input className="wide" placeholder="Search text, e.g. “freight charges from Acme”" value={p.q} onChange={set("q")} aria-label="Search" />
        <select value={p.mode} onChange={set("mode")} aria-label="Mode"><option value="hybrid">Keyword + meaning</option><option value="semantic">Meaning only</option><option value="keyword">Keyword only</option></select>
        <button className="primary">Search</button>
        <input placeholder="Supplier" value={p.supplier} onChange={set("supplier")} />
        <input placeholder="Customer" value={p.customer} onChange={set("customer")} />
        <input placeholder="Currency" maxLength={3} value={p.currency} onChange={set("currency")} />
        <input type="date" value={p.date_from} onChange={set("date_from")} aria-label="From date" />
        <input type="date" value={p.date_to} onChange={set("date_to")} aria-label="To date" />
        <input placeholder="Min total" value={p.min_total} onChange={set("min_total")} inputMode="decimal" />
        <input placeholder="Max total" value={p.max_total} onChange={set("max_total")} inputMode="decimal" />
        <select value={p.needs_review} onChange={set("needs_review")} aria-label="Review state"><option value="">Any review state</option><option value="true">Needs review</option><option value="false">Reviewed or clean</option></select>
      </form>
      {err && <p className="alert error">{err}</p>}
      {res && res.length === 0 && <p className="empty">No matches. Try fewer filters or a different mode.</p>}
      {res?.map((r, i) => (
        <article key={i} className="inv click" onClick={() => go("doc", r.invoice?.document_id || r.document_id)} tabIndex={0}>
          <header><h3>{r.invoice?.invoice_number || r.filename}</h3><span>{r.invoice?.supplier_name}</span><span className="grow" />
            {r.invoice && <b>{fmt(r.invoice.total)} {r.invoice.currency}</b>}</header>
          <small>{r.filename} · {r.match}{r.score != null ? ` · score ${r.score}` : ""}</small>
          {r.snippet && <p className="snip">{r.snippet.slice(0, 220)}</p>}
        </article>))}
    </section>
  );
}

/* ---------------------------------------------------------------- Reconcile */
function Reconcile() {
  const [docs] = usePoll(() => api.documents({ limit: 500 }), [], 8000, false);
  const [sel, setSel] = useState([]);
  const [rep, setRep] = useState(null);
  const [err, setErr] = useState("");
  const toggle = (id) => {
    setRep(null); setErr("");
    setSel((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  };
  return (
    <section>
      <h1>Cross-check documents</h1>
      <p className="lede">Choose two or more documents (PDF with PDF, or PDF with spreadsheet). Invoices with the same number are compared field by field.</p>
      <div className="picker">{docs?.items.filter((d) => TERMINAL.includes(d.status) && d.status !== "failed").map((d) => (
        <label key={d.id}><input type="checkbox" checked={sel.includes(d.id)} onChange={() => toggle(d.id)} /> {d.filename} <small>({d.invoice_count})</small></label>))}</div>
      <button className="primary" disabled={sel.length < 2} onClick={async () => { setErr(""); try { setRep(await api.reconcile(sel)); } catch (e) { setErr(e.message); } }}>Compare {sel.length || ""} documents</button>
      {err && <p className="alert error">{err}</p>}
      {rep && (<>
        <dl className="stats"><div><dt>Compared</dt><dd>{rep.compared_invoice_numbers}</dd></div><div><dt>Matching</dt><dd>{rep.matching}</dd></div><div><dt>Different</dt><dd>{rep.mismatching}</dd></div></dl>
        {rep.mismatches.map((m, i) => (
          <article key={i} className="inv needs_review"><header><h3>{m.invoice_number}</h3></header>
            <table className="tbl"><thead><tr><th>Field</th>{m.records.map((r) => <th key={r.invoice_id}>{r.filename}</th>)}</tr></thead><tbody>
              {m.differences.map((d) => <tr key={d.field}><td>{d.field}</td>{m.records.map((r) => <td key={r.invoice_id}>{String(d.values.find((v) => v.filename === r.filename)?.value ?? "—")}</td>)}</tr>)}
            </tbody></table></article>))}
        {Object.entries(rep.only_in_one_document).map(([id, list]) => (
          <p key={id} className="alert">{list.length} invoice(s) only in {list[0].filename}: {list.map((x) => x.invoice_number).slice(0, 8).join(", ")}</p>))}
      </>)}
    </section>
  );
}

/* ---------------------------------------------------------------- Shell */
export default function App() {
  const parse = () => { const [v, id] = (location.hash.slice(2) || "documents").split("/"); return { view: v, id }; };
  const [route, setRoute] = useState(parse());
  useEffect(() => { const h = () => setRoute(parse()); window.addEventListener("hashchange", h); return () => window.removeEventListener("hashchange", h); }, []);
  const go = (view, id) => { location.hash = id ? `/${view === "doc" ? "doc" : view}/${id}` : `/${view}`; };
  const nav = [["upload", "Upload"], ["documents", "Documents"], ["review", "Review queue"], ["search", "Search"], ["reconcile", "Cross-check"]];
  const v = route.view === "doc" ? "documents" : route.view;
  return (
    <div className="shell">
      <nav aria-label="Main"><div className="brand">DocIntel</div>
        {nav.map(([k, l]) => <a key={k} href={`#/${k}`} className={v === k ? "on" : ""}>{l}</a>)}</nav>
      <main>
        {route.view === "upload" && <Upload go={go} />}
        {route.view === "documents" && <Documents go={go} />}
        {route.view === "doc" && <DocumentView id={route.id} go={go} key={route.id} />}
        {route.view === "review" && <Review go={go} />}
        {route.view === "search" && <Search go={go} />}
        {route.view === "reconcile" && <Reconcile />}
      </main>
    </div>
  );
}
