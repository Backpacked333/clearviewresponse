# ClearView Response

Floor plans for the people going in.

Firefighters, EMS crews and police usually enter a house with no idea of its layout. ClearView
builds a multi-floor model of each house ahead of time from licensed property data. During a
call it shows that model to the dispatcher and responders, and lets the person who called 911
point to the room they are in.

> **Status: working prototype.** The pipeline, live incident server, dispatcher and responder
> console, and caller page all run end to end on the demo house. Before operational use it
> needs agency sign-in, durable storage, and accuracy testing on real listings. See
> [Limitations](#limitations-and-next-steps).

![Dispatcher console: the demo house in 3D, with the caller located in Bedroom 3 and the caller's phone on the right](docs/screenshots/console-3d.jpg)

## How it works

**Before any call.** For each property, ClearView collects whatever licensed data exists:
floor-plan images and photos from the MLS listing, the listing's room table, assessor records,
the building footprint, and resident or agency uploads. Claude reads the floor-plan images and
photos. From that, ClearView builds a **building model**: floors, rooms (with the names a
resident would use), doors, windows, stairs, entry points and hazards. Every room records
where it came from and how confident the model is.

**During a call.**

1. The agency's CAD system opens an incident with the address (`POST /api/incidents`). The
   server finds the building model and returns three links: dispatcher, responder and caller.
2. The **dispatcher console** shows the house in 3D and as 2D floor plans. Responders open the
   same view on a tablet. Everyone sees room status (searching, clear, victim, hazard,
   threat, blocked), markers and notes live.
3. The **caller** gets a link by text. Their page shows only the plain floor plan, floor by
   floor. They tap the room they're in, and that room lights up on every responder's screen.
4. If the caller can't use the link, the dispatcher asks "which room?" and types the answer
   ("my son's room upstairs at the back"). ClearView ranks the matching rooms. Each room also
   has a plain-language description the dispatcher can read back to confirm: *"Upstairs ·
   back-left corner · above the family room"*.

<p>
  <img src="docs/screenshots/console-2d.jpg" width="73%" alt="2D floor plans of all three floors, with entries, hazards and low-confidence rooms marked">
  <img src="docs/screenshots/caller-phone.png" width="24%" alt="The caller's phone after sending their location">
</p>

## Try the demo

Requires Python 3.11+ and Node 20+.

```bash
python -m venv .venv && . .venv/bin/activate
```

```bash
pip install -e ".[dev]"
```

```bash
cd web && npm install && npm run build && cd ..
```

```bash
clearview serve
```

Open <http://127.0.0.1:8000/> and click **Start a demo incident**. The dispatcher console opens.
Click **Create caller link** and open that link on a phone or in a second window. Tap a floor, then a
room, and watch it appear on the console. The demo house at 318 Larkspur Court is fictional;
`python scripts/make_demo.py` regenerates its model.

The start page also links to an offline demo (`demo.html`) that runs the console and the
caller's phone side by side in one page with no server calls. Any static file server can host
`web/dist` on its own.

Run the tests with `pytest`.

## Where the data comes from, and why not Zillow

ClearView does not scrape Zillow or other portals. Their terms prohibit it, listing photos are
copyrighted, and an agency needs data with clear provenance. The same data, and better, is
available through licensed channels: MLS feeds over the RESO Web API (which include
floor-plan images and per-room dimensions), county assessor records, open building
footprints, agency pre-incident plans, and, the most accurate source, opt-in scans from
residents using a phone's LiDAR. Details and a coverage plan are in
[docs/DATA_SOURCES.md](docs/DATA_SOURCES.md).

## How accurate is it?

It depends on the input, and the model says which kind it is. Each room carries a `source`
and a `confidence`. Inferred layouts are labelled **INFERRED** in every view.

| Input | What you get | Use it for |
|---|---|---|
| Resident LiDAR scan, agency pre-plan, 3D tour *(importers planned)* | Measured rooms, doors, windows and stairs | Navigation |
| Floor-plan image in the listing | The layout as drawn, scaled from the printed room dimensions | Navigation; check against the plan's date |
| Listing photos and the room table | The right rooms on the right floors (from what Claude sees in the photos), arranged in a plausible layout | Talking with the caller and orientation, not navigation |
| Property facts only | A typical layout for that kind of house | A rough idea only |

A note on "3D from photos": listing photos are a dozen wide-angle shots that barely overlap,
taken to sell the house. Current multi-view reconstruction can't recover a reliable whole-house
geometry from that. What the photos reliably give is which rooms exist, which floor each is on,
what they connect to, and hazards. ClearView takes exactly that from them and gets geometry from
floor plans, scans and footprints.

Floor-plan reading accuracy can be measured. `clearview eval` draws a listing-style floor plan
from a known model, has Claude read it back, and scores each room: found or not, outline
overlap, area error, and which doors were found.

```bash
clearview eval --out eval-out
```

The next step is to measure the same thing on real licensed listings with surveyed layouts. No
accuracy figures are claimed here until then.

## Building models from real data

Put each property in a folder: `property.json` (address, facts, optional room table,
footprint and sources) plus its images. Files named like `floor-plan.png` are treated as floor
plans. The format is documented in [clearview/ingest/local.py](clearview/ingest/local.py). For
MLS data, `clearview/ingest/reso.py` maps a RESO Web API listing (with its Media and Rooms)
into the same record.

```bash
clearview build path/to/property-folder
```

`--no-vision` skips Claude and infers the layout from the facts and room table.

Reading photos and floor plans uses the Claude API (`claude-opus-5-5`). Sign in once with the
`ant` CLI, or set an API key:

```bash
ant auth login   # or: export ANTHROPIC_API_KEY=...
```

Requests use structured outputs, so every reply is checked against a schema. They also enable
server-side refusal fallback: if a request is declined, the API retries it on a fallback model
instead of failing the build. `clearview build` prints its token usage. Build models for a
whole jurisdiction in advance, not during a call. The Message Batches API halves the cost of a
bulk run.

## Privacy and security

A database of home layouts is dangerous in the wrong hands, so access is tied to emergencies:

- No endpoint lists or searches buildings. A plan can only be opened through a live incident.
- Links carry signed tokens bound to one incident and one role. They expire, and closing the
  incident revokes them.
- The caller sees only the plain floor plan: no hazards, notes, entry points or search
  status.
- Every view is written to an audit log.

A real deployment also needs agency SSO with MFA, CJIS-compliant hosting where required,
durable encrypted storage and a retention policy. See [docs/SECURITY.md](docs/SECURITY.md).

## Integrating with CAD

| Call | Who | Purpose |
|---|---|---|
| `POST /api/incidents` (`X-Agency-Key`) `{address, cad_ref, dispatcher}` | CAD | Open an incident; returns dispatcher, responder and caller links |
| `GET /api/incidents/{id}` (`Authorization: Bearer <token>`) | any role | Incident state and building model, filtered for the role |
| `POST /api/incidents/{id}/events` | any role | Send an event (REST fallback for the WebSocket) |
| `WS /ws/incidents/{id}` | any role | Live events. The first message must be `{"type": "auth", "token": ...}` |
| `POST /api/incidents/{id}/caller-link`, `/responder-link` | dispatcher | Issue more links |
| `POST /api/incidents/{id}/close` | dispatcher | Close the incident and revoke every link |

Events are `room_status`, `caller_location`, `caller_message`, `marker_add`, `marker_remove`
and `note`. Roles and permissions are defined in `clearview/incident.py`.

## Repository layout

```
clearview/
  model.py        building model schema (floors, rooms, openings, stairs, entries, hazards, provenance)
  ingest/         licensed sources -> PropertyRecord (local folder, RESO Web API)
  vision/         Claude: photo observations, room program, floor-plan reading (schemas, prompts)
  floorplan.py    floor-plan reading -> measured building model
  programs.py     room program from photos or the listing's room table
  synthesize.py   layout inference when there is no floor plan
  describe.py     plain-language room descriptions ("Upstairs · back-left corner · ...")
  validate.py     overlaps, unreachable rooms, stairs that land nowhere
  evaluate.py     render a plan from a known model and score a model read back from it
  incident.py     live incident state, roles and permissions
  server/         FastAPI app: incidents, WebSocket, tokens, audit log
web/              dispatcher/responder console, caller page, offline demo (TypeScript, three.js)
scripts/          demo building
docs/             data sources, privacy and security
```

## Limitations and next steps

- **Not tested against the live Claude API yet.** The client code is tested against a fake
  API with the same interface. Run `clearview eval` with credentials first.
- Inferred layouts are guesses about which rooms are where. They help with talking to the
  caller, but they are not for navigating smoke-filled rooms.
- Incident state lives in memory, and sign-in is token links only. Both must change before
  production (see the security doc).
- Next: importers for RoomPlan scans and 3D tours; an editor so agencies can correct and verify
  models; apartment and commercial buildings; offline caching on responder tablets; sending
  links through text-to-911 and CAD SMS gateways.
