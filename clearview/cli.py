"""Command line: build building models and run the server.

  clearview build path/to/property-folder [--no-vision]   # folder layout: clearview/ingest/local.py
  clearview check data/buildings/some-building.json
  clearview eval [--render-only]       # draw a plan from a known model, read it back with Claude, score it
  clearview serve [--port 8000]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .model import Building
from .validate import validate


def cmd_build(args: argparse.Namespace) -> int:
    from .ingest import load_folder
    from .pipeline import build
    from .server.store import BuildingStore

    record = load_folder(args.folder)
    vision = None
    if not args.no_vision:
        from .vision import ClaudeVision

        vision = ClaudeVision(model=args.model)
    building = build(record, vision, log=lambda m: print(f"  {m}", file=sys.stderr))
    path = BuildingStore(Path(args.out)).put(building)
    print(f"wrote {path}  method={building.method}  confidence={building.overall_confidence}")
    for w in building.warnings:
        print(f"  warning: {w}")
    if vision is not None and vision.usage:
        tin = sum(u["input_tokens"] for u in vision.usage)
        tout = sum(u["output_tokens"] for u in vision.usage)
        print(f"  Claude usage: {len(vision.usage)} requests, {tin} input / {tout} output tokens")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    b = Building.model_validate_json(Path(args.file).read_text())
    problems = validate(b)
    for p in problems:
        print(f"  {p}")
    print(f"{args.file}: {len(problems)} problem(s), {len(b.all_rooms())} rooms on {len(b.floors)} floors")
    return 1 if problems else 0


def cmd_eval(args: argparse.Namespace) -> int:
    from .evaluate import render_plan, score

    truth = Building.model_validate_json(Path(args.building).read_text())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    plan = out / "plan.png"
    render_plan(truth).save(plan)
    print(f"wrote {plan}")
    if args.render_only:
        return 0

    from .floorplan import reading_to_building
    from .vision import ClaudeVision, PhotoInput

    vision = ClaudeVision(model=args.model)
    reading, size = vision.read_floor_plan(PhotoInput("plan", plan.read_bytes()))
    (out / "reading.json").write_text(reading.model_dump_json(indent=1))
    got = reading_to_building([(reading, size)], building_id=f"{truth.id}-read", address=truth.address, facts=truth.facts)
    (out / "read-model.json").write_text(got.model_dump_json(indent=1))
    report = score(truth, got)
    (out / "score.json").write_text(json.dumps(report, indent=1))
    for r in report["rooms"]:
        status = f"IoU {r['iou']:.2f}  area {r['area_error']:+.0%}" if r["found"] else f"missed (best IoU {r['iou']:.2f})"
        print(f"  {r['room']:<18} {status}{'' if r['type_ok'] or not r['found'] else '  wrong type'}")
    for k, v in report.items():
        if k != "rooms":
            print(f"{k}: {v}")
    u = vision.usage[-1]
    print(f"Claude usage: {u['input_tokens']} input / {u['output_tokens']} output tokens")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .server import create_app

    uvicorn.run(create_app(), host=args.host, port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="clearview", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build a building model from a property folder")
    b.add_argument("folder")
    b.add_argument("--out", default="data/buildings")
    b.add_argument("--no-vision", action="store_true", help="skip Claude; infer the layout from facts / listing rooms")
    b.add_argument("--model", default="claude-opus-5-5")
    b.set_defaults(fn=cmd_build)
    c = sub.add_parser("check", help="validate a building model JSON file")
    c.add_argument("file")
    c.set_defaults(fn=cmd_check)
    e = sub.add_parser("eval", help="measure floor-plan reading accuracy against a known building model")
    e.add_argument("--building", default="data/buildings/demo-318-larkspur.json")
    e.add_argument("--out", default="eval-out")
    e.add_argument("--render-only", action="store_true", help="only draw the plan image (no Claude call)")
    e.add_argument("--model", default="claude-opus-5-5")
    e.set_defaults(fn=cmd_eval)
    s = sub.add_parser("serve", help="run the incident server (serves web/dist if built)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.set_defaults(fn=cmd_serve)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())

