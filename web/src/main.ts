import './styles.css';
import { IncidentConsole } from './console';
import { api, relUrl, WsTransport } from './transport';
import type { Building, Role, Snapshot } from './types';
import { esc, pageLink, readCredentials } from './util';

interface IncidentResponse {
  role: Role;
  you: string;
  incident: Snapshot['incident'];
  building: Building | null;
}

const app = document.getElementById('app')!;
const { incident: incidentId, token } = readCredentials();

// A link for this same page that only differs in its #token fragment does not reload the page.
window.addEventListener('hashchange', () => {
  if (/(^|[#&])token=/.test(window.location.hash)) window.location.reload();
});

if (incidentId && token) void open(incidentId, token);
else if (incidentId) problem('This link is missing its access key.', 'Open the full link again, or ask the dispatcher for a new one.');
else landing();

async function open(id: string, tok: string): Promise<void> {
  app.innerHTML = `<div class="cv-center"><div class="cv-loading">Loading incident…</div></div>`;
  try {
    const r = await api<IncidentResponse>(`api/incidents/${encodeURIComponent(id)}`, tok);
    if (r.role === 'caller') {
      window.location.replace(relUrl(pageLink('caller.html', id, tok)));
      return;
    }
    if (!r.building) {
      problem('No floor plan is on file for this address yet.', 'The incident is open, but there is nothing to show on the map.');
      return;
    }
    new IncidentConsole(app, {
      building: r.building,
      role: r.role,
      you: r.you,
      transport: new WsTransport(id, tok),
      incidentId: id,
      token: tok,
      address: r.incident.address,
    });
  } catch (e) {
    problem('Could not open this incident.', (e as Error).message);
  }
}

function problem(title: string, detail: string): void {
  app.innerHTML = `<div class="cv-center"><div class="cv-landing-card">
    <h1>${esc(title)}</h1><p class="cv-muted">${esc(detail)}</p>
    <a class="cv-btn" href="./">Back to start</a></div></div>`;
}

function landing(): void {
  app.innerHTML = `<div class="cv-center"><div class="cv-landing-card">
    <div class="cv-brand big"><span class="cv-logo" aria-hidden="true"></span>ClearView Response</div>
    <p>Floor plans and live room-by-room status for emergency response. Dispatch, responders and the caller share one map, so nobody goes in blind.</p>
    <button class="cv-btn primary big" data-act="start">Start a demo incident</button>
    <div class="cv-landing-err" data-k="err" role="alert"></div>
    <a class="cv-btn ghost big" href="./demo.html">Open the offline demo (no server needed)</a>
    <p class="cv-fine">The demo uses a fictional property and synthetic data. To join a live incident, open the link your dispatcher or CAD sent you.</p>
  </div></div>`;
  const btn = app.querySelector<HTMLButtonElement>('[data-act="start"]')!;
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    btn.textContent = 'Starting…';
    try {
      const r = await api<{ incident_id: string; links: { dispatcher: string } }>('api/demo/incident', null, { method: 'POST', body: '{}' });
      window.location.href = relUrl(r.links.dispatcher).toString();
    } catch (e) {
      btn.disabled = false;
      btn.textContent = 'Start a demo incident';
      app.querySelector('[data-k="err"]')!.textContent = `The server did not answer (${(e as Error).message}). The offline demo works without it.`;
    }
  });
}
