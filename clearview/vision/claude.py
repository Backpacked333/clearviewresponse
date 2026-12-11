"""Claude-backed vision steps: listing photos and floor-plan images in, structured data out."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TypeVar

import anthropic
import pydantic

from ..model import Facts
from . import images, prompts
from .schemas import FloorPlanReading, HouseProgram, PhotoBatch, PhotoObservation

DEFAULT_MODEL = "claude-opus-5-5"
# Server-side fallback: if a request is declined by a safety classifier, the API re-runs it on
# the fallback model Anthropic recommends for that category instead of returning a refusal.
FALLBACK_BETA = "server-side-fallback-2026-07-01"

T = TypeVar("T", bound=pydantic.BaseModel)


class VisionError(RuntimeError):
    pass


class VisionRefused(VisionError):
    pass


@dataclass
class PhotoInput:
    id: str
    data: bytes
    caption: str | None = None


class ClaudeVision:
    def __init__(
        self,
        client: anthropic.Anthropic | None = None,
        *,
        model: str = DEFAULT_MODEL,
        effort: str = "medium",
        plan_effort: str = "high",
        batch_size: int = 6,
    ) -> None:
        self.client = client or anthropic.Anthropic()
        self.model = model
        self.effort = effort
        self.plan_effort = plan_effort
        self.batch_size = batch_size
        self.usage: list[dict] = []

    def _parse(self, *, system: str, content: list, output_format: type[T], effort: str, max_tokens: int = 16000) -> T:
        try:
            resp = self.client.beta.messages.parse(
                model=self.model,
                max_tokens=max_tokens,
                betas=[FALLBACK_BETA],
                fallbacks="default",
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                output_config={"effort": effort},
                output_format=output_format,
                messages=[{"role": "user", "content": content}],
            )
        except anthropic.RateLimitError as e:
            raise VisionError(f"rate limited by the Claude API after retries: {e.message}") from e
        except anthropic.APIStatusError as e:
            raise VisionError(f"Claude API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise VisionError(f"could not reach the Claude API: {e}") from e
        except pydantic.ValidationError as e:
            raise VisionError(f"Claude's output did not match the schema: {e}") from e
        if resp.stop_reason == "refusal":
            details = getattr(resp, "stop_details", None)
            raise VisionRefused(f"request declined (category={getattr(details, 'category', None)})")
        if resp.stop_reason == "max_tokens":
            raise VisionError("response truncated at max_tokens; split the request")
        if resp.parsed_output is None:
            raise VisionError("response had no structured output")
        u = resp.usage
        self.usage.append(
            {
                "model": resp.model,
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
                "cache_read_input_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
            }
        )
        return resp.parsed_output

    def observe_photos(self, photos: list[PhotoInput], facts: Facts | None = None) -> list[PhotoObservation]:
        """One observation per photo, in batches that share the cached system prompt."""
        out: list[PhotoObservation] = []
        facts_text = json.dumps((facts or Facts()).model_dump(exclude_none=True), sort_keys=True)
        for i in range(0, len(photos), self.batch_size):
            batch = photos[i : i + self.batch_size]
            content: list[dict] = []
            for p in batch:
                head = f"Photo id: {p.id}"
                if p.caption:
                    head += f"\nListing caption (from the listing, may be inaccurate): {p.caption}"
                content.append({"type": "text", "text": head})
                content.append(images.photo_block(p.data))
            content.append({"type": "text", "text": f"Property facts: {facts_text}\nReturn one observation per photo, in the order given."})
            result = self._parse(system=prompts.PHOTO_SYSTEM, content=content, output_format=PhotoBatch, effort=self.effort)
            by_id = {o.photo_id: o for o in result.photos}
            out.extend(by_id[p.id] for p in batch if p.id in by_id)
        return out

    def plan_house(self, observations: list[PhotoObservation], facts: Facts, listing_rooms: list[dict] | None = None) -> HouseProgram:
        """Reconcile per-photo observations and facts into one room program for the building."""
        text = (
            "Property facts:\n"
            + json.dumps(facts.model_dump(exclude_none=True), sort_keys=True)
            + "\n\nRoom data from the listing (may be incomplete):\n"
            + json.dumps(listing_rooms or [], sort_keys=True)
            + "\n\nPer-photo observations:\n"
            + json.dumps([o.model_dump() for o in observations])
        )
        return self._parse(
            system=prompts.PROGRAM_SYSTEM,
            content=[{"type": "text", "text": text}],
            output_format=HouseProgram,
            effort=self.plan_effort,
        )

    def read_floor_plan(self, photo: PhotoInput) -> tuple[FloorPlanReading, tuple[int, int]]:
        """Read a floor-plan image. Returns the reading and the pixel size the coordinates refer to."""
        block, (w, h) = images.plan_block(photo.data)
        content = [
            block,
            {"type": "text", "text": f"This floor plan image is {w} x {h} pixels. Give every coordinate in that pixel space."},
        ]
        reading = self._parse(system=prompts.FLOORPLAN_SYSTEM, content=content, output_format=FloorPlanReading, effort=self.plan_effort)
        return reading, (w, h)
