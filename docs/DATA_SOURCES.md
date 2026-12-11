# Where building data comes from

ClearView builds one model per building from whatever licensed data exists for it, records
where every part of the model came from, and shows that provenance to responders. This page
covers which sources to use, which not to, and why.

## Why not scrape Zillow and other listing portals

Scraping portals would get coverage quickly, but an agency can't rely on it:

- **Terms of use.** Zillow, Redfin, Realtor.com and similar sites prohibit automated
  collection. Getting around their bot protection is a contract and computer-access problem
  for the vendor, and a procurement problem for any agency that buys the product.
- **Copyright.** Listing photos belong to the photographers and brokers who license them to
  the MLS. Courts have upheld those rights against the portals themselves
  (*VHT, Inc. v. Zillow Group*, 9th Cir. 2019). Copying them into a government database
  without a license is infringement.
- **Provenance.** Public-safety buyers ask where data came from and under what rights. A
  licensed feed answers that question; a scraper doesn't.
- **Staleness.** A portal shows the house as it was when it last sold, which may be ten years
  and two renovations ago. Licensed feeds carry timestamps, and ClearView shows "data as of"
  to responders.

The same data is available through channels that allow this use. The sources below are listed
from most to least accurate.

## Sources, best first

| Source | What it gives | How to get it | Adapter |
|---|---|---|---|
| **Resident scans** (iPhone/iPad LiDAR via Apple RoomPlan, or a guided photo capture) | Measured rooms, doors, windows, stairs; who lives where and access needs, if the resident chooses to share them | An opt-in premise-profile program run by the agency (similar to Smart911 or RapidSOS premise profiles) | planned: RoomPlan USDZ/JSON importer |
| **Agency pre-incident plans** | Verified layouts, hazards, utility shutoffs, Knox box, standpipes | Existing pre-plan programs (NFPA 1620, now part of NFPA 1660); permit drawings the jurisdiction already holds | `clearview build` on a folder; manual editor planned |
| **3D tours** (Matterport and similar) | Measured geometry of every room | Partnership with the tour provider, with the owner's or listing agent's permission | planned |
| **Floor-plan images in MLS listings** | Room shapes and dimensions as drawn | MLS data license (below); Claude reads the plan image | `clearview/floorplan.py` |
| **MLS listing data** via the [RESO Web API](https://www.reso.org/reso-web-api/) | Facts, the per-room table (type, level, dimensions), photos, floor-plan images | A data license from the MLS, or from a vendor that redistributes MLS data (for example Bridge Interactive, Trestle, MLS Grid, Spark), whose terms cover public-safety use | `clearview/ingest/reso.py` |
| **Assessor (CAMA) records** | Stories, basement, living area, year built, construction; many counties also keep a dimensioned outline of each floor | The county assessor directly (public records), or aggregators such as ATTOM, Cotality (formerly CoreLogic) and Regrid | `clearview build` folder (`facts`, `footprint_m`) |
| **Open building footprints** | Exterior outline and orientation | Overture Maps, Microsoft Global ML Building Footprints, OpenStreetMap (check each license: ODbL and CDLA have attribution and share-alike terms) | `footprint_lonlat` in the folder format |

## What an ingest adapter must provide

Every adapter returns a `PropertyRecord` (`clearview/ingest/base.py`) with:

- `sources`: one `DataSource` per input, with `kind`, `ref` (listing key, parcel ID, upload
  ID), `captured_at` and `license`. These are copied into the building model and shown to
  responders.
- photos only from a source whose license covers this use. Photos are sent to Claude to be
  read and need not be kept afterwards. The building model stores geometry and short text, not
  images.

## Coverage strategy for an agency

1. Ask for opt-in scans and profiles from residents who most need them: people with mobility
   or cognitive impairments, oxygen users, and households with children. A scan is far more
   accurate than anything derived from listings.
2. Load the jurisdiction's own pre-plans and permit drawings.
3. Fill in the rest from a licensed MLS feed (floor plans where they exist, photos and room
   tables otherwise) and assessor data. Build models for the whole jurisdiction in advance
   instead of during a call. The Message Batches API halves the Claude cost of a bulk run.
4. Re-run when a property is relisted or a permit is issued, since either can mean the layout
   changed.
5. Exclude addresses in the state's Address Confidentiality Program, and give residents an
   opt-out.
