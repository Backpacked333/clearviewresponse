# Privacy and security

A database of floor plans, showing where the bedrooms are and how to get into each house, is
valuable to burglars, stalkers and abusers, and could be misused by insiders (for example an
officer looking up an ex-partner's house). ClearView is designed so the data is useful during
an emergency and hard to use for anything else.

## What the code enforces

- **No browsing.** No endpoint lists buildings or searches them by address. A floor plan can
  only be opened through an incident: an agency system (CAD) opens the incident with the
  address, and the server returns links for dispatcher, responders and caller.
- **Incident-bound, expiring tokens.** Each link carries an HMAC-signed token bound to one
  incident, one role and a display name. Tokens expire after 12 hours (2 hours for the caller)
  and stop working when the incident is closed (`clearview/server/auth.py`).
- **Least privilege by role** (`clearview/incident.py`):
  - *Caller*: sees only the plain floor plan and their own location. No hazards, tactical
    notes, entry points, data sources, room search status or incident log. The only thing a
    caller can send is their own location.
  - *Responder*: room status, markers, notes, caller location.
  - *Dispatcher*: everything, plus messages to the caller and creating links.
- **Server-side validation.** The server stamps each event with sequence number, time, sender
  and role. It rejects unknown rooms, floors and statuses and caps text length. Clients cannot
  forge another role.
- **Audit log** (`clearview/server/audit.py`): every incident opened, every building view,
  every live connection, every link created, with actor, role, incident and IP address. Keep
  it longer than the incident data, and review it.
- **Minimal data in prompts.** Claude receives listing photos, floor-plan images and property
  facts. Never names, phone numbers or incident details. Its instructions are to describe the
  building and ignore people and personal belongings, and its output is constrained to a fixed
  schema.

## What a deployment must add

This repository is a working prototype, not an accredited system. Before real use:

- **Identity:** put agency SSO with multi-factor authentication in front of the dispatcher and
  responder roles, and issue tokens only after sign-in. If criminal justice information is
  involved, meet the FBI CJIS Security Policy (advanced authentication, encryption, audit,
  personnel screening).
- **Transport and storage:** TLS everywhere, encryption at rest for building models and audit
  logs, secrets (`CLEARVIEW_SECRET`, `CLEARVIEW_AGENCY_KEY`) in a secrets manager, and
  `CLEARVIEW_DEMO=0`.
- **Persistence:** incident state is currently in memory. A production server needs durable
  storage with a retention policy (for example, delete incident state 30 days after closing;
  keep the audit log as long as policy requires).
- **Rate limiting and abuse detection** on the incident endpoints, and alerts on unusual
  access patterns, such as one user opening many buildings.
- **Caller links:** send them through the agency's text-to-911 or CAD SMS gateway, never from
  a personal phone. Consider binding a caller token to the first device that opens it.
- **Data governance:** exclude Address Confidentiality Program addresses, offer residents an
  opt-out, honor data-license terms, and publish a policy that says who may open a plan and
  for which incident types.
- **Model review:** have a person review models before they are marked verified. Inferred
  layouts are labelled as such everywhere, and that labelling must stay.
- **Claude API data handling:** check your organization's data-retention settings and
  commercial terms with Anthropic for public-sector use.

## Reporting a vulnerability

Open a private security advisory on the repository, or contact the maintainers directly. Do
not file public issues for vulnerabilities.
