import { getConnection } from './storage';

export type AssistantEvent =
  | { event: 'text'; data: { delta: string } }
  | { event: 'tool'; data: { name: string; status: 'start' | 'done' | 'error' } }
  | { event: 'proposal'; data: { proposed_plan_id: string; diff: unknown } }
  | { event: 'done'; data: { text: string } }
  | { event: 'error'; data: { message: string } };

/** Parses complete SSE blocks from a growing buffer. Returns events and the unparsed rest. */
export function parseSse(buffer: string): { events: AssistantEvent[]; rest: string } {
  const blocks = buffer.split('\n\n');
  const rest = blocks.pop() ?? '';
  const events: AssistantEvent[] = [];
  for (const block of blocks) {
    let event = '';
    let data = '';
    for (const line of block.split('\n')) {
      if (line.startsWith('event: ')) event = line.slice(7);
      else if (line.startsWith('data: ')) data += line.slice(6);
    }
    if (event && data) {
      try {
        events.push({ event, data: JSON.parse(data) } as AssistantEvent);
      } catch {
        // ignore malformed block
      }
    }
  }
  return { events, rest };
}

/**
 * React Native's fetch cannot stream response bodies, XMLHttpRequest progress events can.
 * Returns a function that aborts the request.
 */
export function streamAssistant(
  body: { plan_id: string | null; text: string },
  onEvent: (e: AssistantEvent) => void,
): () => void {
  const { baseUrl, token } = getConnection();
  const xhr = new XMLHttpRequest();
  let seen = 0;
  let buffer = '';
  let finished = false;
  const timer = setTimeout(() => {
    if (!finished) {
      xhr.abort();
      onEvent({ event: 'error', data: { message: 'Zeitüberschreitung beim Assistenten.' } });
    }
  }, 75000);
  const consume = () => {
    const chunk = xhr.responseText.slice(seen);
    seen = xhr.responseText.length;
    const parsed = parseSse(buffer + chunk);
    buffer = parsed.rest;
    for (const e of parsed.events) {
      if (e.event === 'done' || e.event === 'error') finished = true;
      onEvent(e);
    }
  };
  xhr.open('POST', `${baseUrl}/assistant/messages`);
  xhr.setRequestHeader('Authorization', `Bearer ${token}`);
  xhr.setRequestHeader('Content-Type', 'application/json');
  xhr.onprogress = consume;
  xhr.onload = () => {
    consume();
    clearTimeout(timer);
    if (xhr.status !== 200 && !finished) {
      onEvent({ event: 'error', data: { message: `Assistent nicht verfügbar (${xhr.status}).` } });
    }
  };
  xhr.onerror = () => {
    clearTimeout(timer);
    if (!finished) onEvent({ event: 'error', data: { message: 'Backend nicht erreichbar.' } });
  };
  xhr.send(JSON.stringify(body));
  return () => {
    finished = true;
    clearTimeout(timer);
    xhr.abort();
  };
}
