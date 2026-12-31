import { useEffect, useRef, useState } from "react";
import { api, streamUrl } from "../api";
import type { EventRow, RequestRow } from "../types";

/** Live log of a request: server-sent events, falling back to polling where EventSource is missing. */
export function useEvents(id: string, onState?: (row: RequestRow) => void) {
  const [events, setEvents] = useState<EventRow[]>([]);
  const [live, setLive] = useState(false);
  const cb = useRef(onState);
  cb.current = onState;

  useEffect(() => {
    setEvents([]);
    let closed = false;
    const add = (ev: EventRow) => setEvents((cur) => (cur.some((e) => e.id === ev.id) ? cur : [...cur, ev]));

    if (typeof EventSource === "undefined") {
      const tick = () => api.timeline(id).then((rows) => !closed && setEvents(rows)).catch(() => undefined);
      void tick();
      const t = setInterval(tick, 2000);
      return () => { closed = true; clearInterval(t); };
    }
    const es = new EventSource(streamUrl(id));
    es.onopen = () => setLive(true);
    es.onerror = () => setLive(false);
    es.addEventListener("event", (m) => add(JSON.parse((m as MessageEvent).data) as EventRow));
    es.addEventListener("state", (m) => cb.current?.(JSON.parse((m as MessageEvent).data) as RequestRow));
    es.addEventListener("done", () => { setLive(false); es.close(); });
    return () => { closed = true; es.close(); };
  }, [id]);

  return { events, live };
}
