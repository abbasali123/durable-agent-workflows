import { useCallback, useEffect, useState } from "react";
import { api, getApiKey, setApiKey } from "./api";
import { Inbox } from "./pages/Inbox";
import { Memory } from "./pages/Memory";
import { NewRequest } from "./pages/NewRequest";
import { RequestDetail } from "./pages/RequestDetail";
import { Requests } from "./pages/Requests";
import type { AppConfig } from "./types";
import { parseRoute, span } from "./utils";

const NAV: [string, string, string][] = [
  ["requests", "#/", "Requests"], ["new", "#/new", "New request"], ["inbox", "#/inbox", "Approver inbox"], ["memory", "#/memory", "Agent memory"],
];

export default function App() {
  const [route, setRoute] = useState(() => parseRoute(window.location.hash));
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [needsKey, setNeedsKey] = useState(false);
  const [key, setKey] = useState(getApiKey());

  useEffect(() => {
    const on = () => setRoute(parseRoute(window.location.hash));
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const load = useCallback(() => {
    api.config().then((c) => { setConfig(c); setNeedsKey(false); }).catch((e: { status?: number }) => setNeedsKey(e.status === 401));
  }, []);
  useEffect(load, [load]);

  const active = route.name === "request" ? "requests" : route.name;
  return (
    <div className="shell">
      <aside className="sidebar">
        <a className="brand" href="#/"><span className="logo">⏳</span> Durable Agents</a>
        <nav aria-label="Main">
          {NAV.map(([name, href, label]) => <a key={name} href={href} className={active === name ? "nav active" : "nav"}>{label}</a>)}
        </nav>
        {config && (
          <div className="policy small muted">
            <strong>Policy</strong>
            <div>auto ≤ ${config.auto_approve_limit.toLocaleString()}</div>
            <div>manager ≤ ${config.manager_limit.toLocaleString()}</div>
            <div>remind every {span(config.reminder_after_s)}</div>
            <div>escalate after {span(config.escalate_after_s)}</div>
            <div>expire after {span(config.expire_after_s)}</div>
            <div>model: {config.model}</div>
          </div>
        )}
        <details className="settings">
          <summary>Settings</summary>
          <label htmlFor="apikey">API key</label>
          <input id="apikey" type="password" value={key} onChange={(e) => setKey(e.target.value)} />
          <button className="btn small" onClick={() => { setApiKey(key); load(); }}>Save</button>
        </details>
      </aside>
      <main className="main" key={`${route.name}${route.id ?? ""}`}>
        {needsKey ? <p className="error">This server requires an API key. Enter it under Settings.</p> : (
          route.name === "request" ? <RequestDetail id={route.id!} /> :
          route.name === "new" ? <NewRequest config={config} /> :
          route.name === "inbox" ? <Inbox /> :
          route.name === "memory" ? <Memory /> : <Requests />
        )}
      </main>
    </div>
  );
}
