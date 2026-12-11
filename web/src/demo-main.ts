// Fully offline demo: one in-browser incident server, the dispatcher console on the left and the
// caller's phone on the right. No network requests.
import './styles.css';
import demoBuilding from '../../data/buildings/demo-318-larkspur.json';
import { CallerApp } from './caller';
import { IncidentConsole } from './console';
import { emptyIncident, LocalServer, redactForCaller } from './incident';
import { LocalTransport } from './transport';
import type { Building } from './types';
import { oneLine } from './util';

const building = demoBuilding as unknown as Building;
const incident = emptyIncident('DEMO-0042', oneLine(building.address), building.id);
const server = new LocalServer(building, incident);

const app = document.getElementById('app')!;
app.innerHTML = `
<div class="demo">
  <div class="demo-banner" role="note"><b>DEMO</b><span>Fictional property, synthetic data. Not a real address or a real incident.</span>
    <button class="demo-reset" data-act="demo-reset">Reset demo</button></div>
  <div class="demo-main">
    <div class="demo-console" data-k="console"></div>
    <div class="demo-phone-col">
      <div class="demo-phone-label">Caller's phone</div>
      <div class="demo-phone"><div class="demo-phone-screen" data-k="phone"></div></div>
      <div class="demo-phone-hint">In a real call the caller opens this from a text message. Try it: pick a floor, then a room.</div>
    </div>
  </div>
</div>`;

new IncidentConsole(app.querySelector<HTMLElement>('[data-k="console"]')!, {
  building,
  role: 'dispatcher',
  you: 'Dispatch',
  transport: new LocalTransport(server, 'dispatcher', 'Dispatch'),
  incidentId: incident.id,
  demo: true,
});

new CallerApp(app.querySelector<HTMLElement>('[data-k="phone"]')!, {
  building: redactForCaller(building),
  transport: new LocalTransport(server, 'caller', 'Caller'),
});

app.querySelector('[data-act="demo-reset"]')!.addEventListener('click', () => server.reset());
