import './styles.css';
import { CallerApp } from './caller';
import { api, relUrl, WsTransport } from './transport';
import type { Building, Role } from './types';
import { esc, pageLink, readCredentials } from './util';

const app = document.getElementById('app')!;
const { incident: incidentId, token } = readCredentials();
window.addEventListener('hashchange', () => {
  if (/(^|[#&])token=/.test(window.location.hash)) window.location.reload();
});

function problem(title: string, detail: string): void {
  app.innerHTML = `<div class="cc"><main class="cc-body"><div class="cc-done closed"><h1>${esc(title)}</h1><p class="cc-lead">${esc(detail)}</p></div></main></div>`;
}

async function open(id: string, tok: string): Promise<void> {
  app.innerHTML = `<div class="cc"><main class="cc-body"><p class="cc-lead">Loading…</p></main></div>`;
  try {
    const r = await api<{ role: Role; building: Building | null }>(`api/incidents/${encodeURIComponent(id)}`, tok);
    if (r.role !== 'caller') {
      window.location.replace(relUrl(pageLink('./', id, tok)));
      return;
    }
    if (!r.building) {
      problem('No floor plan for this address.', 'Tell the dispatcher where you are on the phone.');
      return;
    }
    new CallerApp(app, { building: r.building, transport: new WsTransport(id, tok) });
  } catch {
    problem("This link isn't working.", 'It may have expired. Please tell the dispatcher on the phone where you are.');
  }
}

if (incidentId && token) void open(incidentId, token);
else problem("This link isn't complete.", 'Please ask the dispatcher to send it again.');
