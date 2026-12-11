"""The Claude client, against a fake API: request shape, batching, image sizing, error handling."""

import base64
import io
import math
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from PIL import Image

from clearview.vision import ClaudeVision, PhotoInput, VisionError, VisionRefused
from clearview.vision.claude import FALLBACK_BETA
from clearview.vision.images import PHOTO_MAX_TOKENS, resized_size
from clearview.vision.schemas import FloorPlanReading, PhotoBatch, PhotoObservation


def jpeg(w, h, color=(180, 170, 150)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="JPEG")
    return buf.getvalue()


def obs(pid, room_type="kitchen") -> PhotoObservation:
    return PhotoObservation(
        photo_id=pid, scene="interior", room_type=room_type, room_label=room_type.title(), floor="main", floor_evidence="",
        approx_width_m=None, approx_depth_m=None, openings=[], adjacent_spaces=[], distinguishing_features=[], tactical=[], confidence=0.8,
    )  # fmt: skip


def response(parsed, stop_reason="end_turn", category=None):
    return SimpleNamespace(
        stop_reason=stop_reason,
        stop_details=SimpleNamespace(category=category) if category else None,
        parsed_output=parsed,
        model="claude-opus-5-5",
        usage=SimpleNamespace(input_tokens=1000, output_tokens=200, cache_read_input_tokens=0),
    )


class FakeClient:
    def __init__(self, *responses):
        self.queue = list(responses)
        self.calls: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))

    def _parse(self, **kwargs):
        self.calls.append(kwargs)
        r = self.queue.pop(0)
        if isinstance(r, Exception):
            raise r
        return r(kwargs) if callable(r) else r


def echo_batch(kwargs):
    """Answer with one observation per photo id in the request, in reverse order."""
    ids = [b["text"].split("\n")[0].removeprefix("Photo id: ") for b in kwargs["messages"][0]["content"] if b["type"] == "text" and b["text"].startswith("Photo id:")]
    return response(PhotoBatch(photos=[obs(i) for i in reversed(ids) if i != "p3"]))  # the model skipped p3


def test_photos_are_batched_and_requests_are_well_formed():
    fake = FakeClient(echo_batch, echo_batch)
    v = ClaudeVision(fake, batch_size=6)
    photos = [PhotoInput(f"p{i}", jpeg(64, 48), caption="Updated kitchen" if i == 0 else None) for i in range(8)]
    out = v.observe_photos(photos)
    assert [o.photo_id for o in out] == ["p0", "p1", "p2", "p4", "p5", "p6", "p7"]  # input order, skipped one dropped
    assert len(fake.calls) == 2
    call = fake.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["betas"] == [FALLBACK_BETA] and call["fallbacks"] == "default"
    assert call["output_config"] == {"effort": "medium"}
    assert call["output_format"] is PhotoBatch
    assert call["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "thinking" not in call and "temperature" not in call
    content = call["messages"][0]["content"]
    assert content[0]["text"].startswith("Photo id: p0\nListing caption")
    assert content[1]["type"] == "image" and content[1]["source"]["media_type"] == "image/jpeg"
    assert sum(1 for b in content if b["type"] == "image") == 6
    assert len(v.usage) == 2


def test_large_photos_are_downscaled_to_the_token_budget():
    fake = FakeClient(echo_batch)
    ClaudeVision(fake).observe_photos([PhotoInput("p0", jpeg(4000, 3000))])
    data = fake.calls[0]["messages"][0]["content"][1]["source"]["data"]
    img = Image.open(io.BytesIO(base64.b64decode(data)))
    assert math.ceil(img.width / 28) * math.ceil(img.height / 28) <= PHOTO_MAX_TOKENS
    assert abs(img.width / img.height - 4 / 3) < 0.02


def test_floor_plan_coordinates_refer_to_the_image_sent():
    reading = FloorPlanReading(is_floor_plan=True, floors=[], total_area_text=None, notes="")
    fake = FakeClient(response(reading))
    got, size = ClaudeVision(fake).read_floor_plan(PhotoInput("plan", jpeg(5000, 3500, (255, 255, 255))))
    assert got is reading
    assert size == resized_size(5000, 3500, 2576, 4784)
    call = fake.calls[0]
    assert call["output_config"] == {"effort": "high"}
    block, text = call["messages"][0]["content"]
    assert block["source"]["media_type"] == "image/png"
    assert f"{size[0]} x {size[1]} pixels" in text["text"]
    img = Image.open(io.BytesIO(base64.b64decode(block["source"]["data"])))
    assert img.size == size


def test_refusal_truncation_and_api_errors_raise():
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    fake = FakeClient(
        response(None, stop_reason="refusal", category="cyber"),
        response(None, stop_reason="max_tokens"),
        anthropic.InternalServerError("overloaded", response=httpx.Response(529, request=req), body=None),
        anthropic.APIConnectionError(request=req),
    )
    v = ClaudeVision(fake)
    photo = [PhotoInput("p0", jpeg(32, 32))]
    with pytest.raises(VisionRefused):
        v.observe_photos(photo)
    with pytest.raises(VisionError, match="max_tokens"):
        v.observe_photos(photo)
    with pytest.raises(VisionError, match="529"):
        v.observe_photos(photo)
    with pytest.raises(VisionError, match="could not reach"):
        v.observe_photos(photo)
    assert v.usage == []


def test_resized_size_keeps_small_images():
    assert resized_size(800, 600, 2576, 4784) == (800, 600)
    w, h = resized_size(3000, 9000, 2576, 4784)
    assert h <= 2576 and math.ceil(w / 28) * math.ceil(h / 28) <= 4784
