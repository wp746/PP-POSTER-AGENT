import base64
import io
import json
from pathlib import Path

import pytest
from PIL import Image

from poster_agent import studio
from poster_agent.core import PosterError, read_json


def picture(color="red", size=(32, 48)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


def upload(color="red"):
    return {"data": "data:image/png;base64," + base64.b64encode(picture(color)).decode()}


def setup_provider(tmp_path):
    studio.save_provider(tmp_path, {"base_url": "https://yunwuapi.cc/v1", "model": "gpt-image-2.5", "api_key": "private-test-key", "allow_fake_dns": True})


def test_food_multireference_a_review_b_gate_and_no_resend(tmp_path, monkeypatch):
    setup_provider(tmp_path)
    seen = []
    image = base64.b64encode(picture("blue", (2160, 3840))).decode()

    def fake_http(url, body=None, headers=None, fake_dns_hosts=None, timeout=None):
        assert headers["Authorization"] == "Bearer private-test-key"
        payload = json.loads(body)
        seen.append((url, payload))
        assert payload["model"] == "gpt-image-2.5"
        assert len(payload["images"]) == 2
        assert payload["size"] == "2160x3840"
        return json.dumps({"data": [{"b64_json": image}]}).encode(), {"x-request-id": "test"}

    monkeypatch.setattr(studio, "http", fake_http)
    job = studio.create_job(tmp_path, {"kind": "food", "style": "editorial", "prompt": "二大爷饭馆 杏鲍菇辣炒牛肉 15509159527", "images": [upload(), upload("yellow")]})
    assert job["status"] == "PREPARED"
    a = studio.render(tmp_path, job["id"])
    assert a["status"] == "AWAITING_VISUAL_REVIEW"
    assert "## A1" in Path(tmp_path, "projects", "studio", job["id"], "A.prompt.txt").read_text()
    with pytest.raises(PosterError):
        studio.render(tmp_path, job["id"])
    with pytest.raises(PosterError):
        studio.continue_food(tmp_path, job["id"])
    checks = dict.fromkeys(("viewed_actual_image", "identity", "arrangement", "vessel", "copy", "canvas"), True)
    with pytest.raises(PosterError):
        studio.review(tmp_path, job["id"], "PASS")
    studio.review(tmp_path, job["id"], "PASS", checks)
    studio.continue_food(tmp_path, job["id"])
    b = studio.render(tmp_path, job["id"])
    assert b["status"] == "AWAITING_VISUAL_REVIEW"
    assert b["calls"] == 2
    assert len(seen) == 2
    assert seen[0][0].endswith("/images/edits")
    assert seen[1][1]["images"][0]["image_url"].startswith("data:image/png;base64,")
    assert "## B1" in Path(tmp_path, "projects", "studio", job["id"], "B.prompt.txt").read_text()


def test_event_text_only_uses_generation_and_unknown_is_not_retried(tmp_path, monkeypatch):
    setup_provider(tmp_path)
    routes = []

    def failed_http(url, body=None, headers=None, fake_dns_hosts=None, timeout=None):
        routes.append(url)
        raise PosterError("HTTP_503")

    monkeypatch.setattr(studio, "http", failed_http)
    job = studio.create_job(tmp_path, {"kind": "event", "style": "auto", "prompt": "西安活动；时间待定", "images": []})
    result = studio.render(tmp_path, job["id"])
    assert result["status"] == "OUTCOME_UNKNOWN"
    assert routes[0].endswith("/images/generations")
    with pytest.raises(PosterError):
        studio.render(tmp_path, job["id"])
    assert len(routes) == 1


def test_config_private_and_never_exposed(tmp_path):
    setup_provider(tmp_path)
    conf = tmp_path / ".local" / "studio-provider.json"
    assert conf.stat().st_mode & 0o077 == 0
    assert "api_key" not in studio.public_config(tmp_path)
    assert studio.public_config(tmp_path)["model"] == "gpt-image-2.5"
    with pytest.raises(PosterError):
        studio.save_provider(tmp_path, {"base_url": "https://evil.example/v1", "model": "gpt-image-2.5"})


def test_food_requires_original_and_style_is_allowlisted(tmp_path):
    with pytest.raises(PosterError):
        studio.create_job(tmp_path, {"kind": "food", "style": "auto", "prompt": "dish", "images": []})
    with pytest.raises(PosterError):
        studio.create_job(tmp_path, {"kind": "event", "style": "../../foo", "prompt": "event", "images": []})


def test_one_column_rounding_preserves_provider_original(tmp_path, monkeypatch):
    setup_provider(tmp_path)
    raw = base64.b64encode(picture("green", (2159, 3840))).decode()
    monkeypatch.setattr(studio, "http", lambda *a, **k: (json.dumps({"data": [{"b64_json": raw}]}).encode(), {}))
    job = studio.create_job(tmp_path, {"kind": "event", "style": "auto", "prompt": "Concert", "images": []})
    result = studio.render(tmp_path, job["id"])
    assert result["provider_size"] == [2159, 3840]
    assert result["actual_size"] == [2160, 3840]
    assert (tmp_path / "projects" / "studio" / job["id"] / "EVENT.provider.png").exists()
