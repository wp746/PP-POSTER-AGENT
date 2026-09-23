"""Explicit host-reviewed food trial, using the same CLI and checked transport.

This is not automatic vision certification. Every review is attributed to a host.
Unknown generation outcomes are retained and never automatically resubmitted.
"""
from __future__ import annotations

import base64
import json
import re
import shutil
import time
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

from .core import atomic_write, digest, read_json, require, write_json
from .provider import data_url, http, image_bytes
from .store import exclusive

CHECKS = {"identity", "geometry_arrangement", "surface", "vessel", "hero", "finish", "copy"}


def initialize(source: Path, brief: Path, job: Path):
    require(not job.exists(), "Pilot job already exists")
    facts = read_json(brief)
    require(facts.get("workflow") in {"A", "B"}, "Choose workflow A or B")
    require(bool(facts.get("dna")), "Host must inspect source and record DNA")
    content = source.read_bytes()
    with Image.open(source) as im:
        im.verify()
    job.mkdir(parents=True)
    atomic_write(job / "source.jpg", content)
    write_json(job / "pilot.json", {"schema": 1, "workflow": facts["workflow"],
        "source_hash": digest(content), "brief": facts, "renders": {}, "reviews": {},
        "review_mode": "HOST_VISION_PILOT", "calls": 0, "status": "PREPARED"})
    return {"job": str(job), "status": "PREPARED", "review_mode": "HOST_VISION_PILOT"}


def checked_image(job, manifest, stage):
    entry = manifest["renders"].get(stage)
    require(entry is not None and entry.get("status") == "RETURNED", "Required image missing")
    path = job / (stage + ".png")
    require(digest(path.read_bytes()) == entry["image_hash"], "Image hash changed")
    return path


def render(job: Path, root: Path, stage: str, prompt_path: Path, execute: bool, max_calls: int):
    require(execute, "Paid image request requires --execute")
    with exclusive(job):
        m = read_json(job / "pilot.json")
        require(digest((job / "source.jpg").read_bytes()) == m["source_hash"], "Source hash changed")
        require(stage not in m["renders"], "Attempt already recorded; inspect outcome, do not resend")
        require(m["calls"] < max_calls, "Cumulative call cap reached")
        if stage == "A":
            reference = job / "source.jpg"
        else:
            require(m["workflow"] == "B", "A workflow cannot generate a KV")
            review = m["reviews"].get("A", {})
            require(review.get("decision") == "PASS", "Current A needs host visual PASS before B")
            reference = checked_image(job, m, "A")
            require(review.get("image_hash") == digest(reference.read_bytes()), "A review is stale")
        prompt = prompt_path.read_text(encoding="utf-8")
        prefix = "A" if stage == "A" else "B"
        blocks = re.findall(r"^## ([AB][1-6]) ", prompt, re.M)
        require(blocks == [prefix + str(i) for i in range(1, 7)], "Exactly six ordered prompt blocks required")
        config = read_json(root / ".local/food-pilot-provider.json")
        base = config["base_url"].rstrip("/")
        host = urlsplit(base).hostname
        require(host in {"yunwu.ai", "api.yunwu.ai", "yunwuapi.cc"}, "Unsupported pilot provider")
        body = json.dumps({"model": config["model"], "prompt": prompt, "size": "2160x3840",
            "resolution": "4k", "quality": "high", "n": 1,
            "images": [{"image_url": data_url(reference)}]}).encode()
        atomic_write(job / (stage + ".prompt.txt"), prompt.encode())
        entry = {"status": "OUTCOME_UNKNOWN", "reference_hash": digest(reference.read_bytes()),
            "prompt_hash": digest(prompt.encode()), "requested_size": [2160, 3840],
            "provider": host, "model": config["model"], "started_at": time.time()}
        m["renders"][stage] = entry
        m["calls"] += 1
        m["status"] = "GENERATING_" + stage
        write_json(job / "pilot.json", m)
        fake_hosts = {host} if config.get("allow_fake_dns") else set()
        response, headers = http(base + "/images/edits", body,
            {"Authorization": "Bearer " + config["api_key"], "Content-Type": "application/json"},
            fake_hosts, timeout=600)
        atomic_write(job / (stage + ".response.json"), response)
        entry.update(status="RESPONSE_SAVED", response_hash=digest(response),
            request_id=headers.get("x-request-id"))
        m["status"] = "DOWNLOAD_PENDING_" + stage
        write_json(job / "pilot.json", m)
        return _download(job, m, stage, config.get("allow_fake_dns", False))


def _download(job, m, stage, allow_fake_dns):
    entry = m["renders"][stage]
    response = (job / (stage + ".response.json")).read_bytes()
    require(digest(response) == entry.get("response_hash"), "Saved response changed")
    payload = json.loads(response)
    item = payload.get("data", [{}])[0]
    if item.get("b64_json"):
        content = base64.b64decode(item["b64_json"], validate=True)
    elif item.get("url"):
        # The authenticated image response supplies this asset URL. Download with
        # no Authorization header. Fake-IP exception remains limited to 198.18/15;
        # private/loopback/link-local hosts are still rejected by checked transport.
        host = urlsplit(item["url"]).hostname
        content, _ = http(item["url"], fake_dns_hosts={host} if allow_fake_dns else set(), timeout=180)
    else:
        require(False, "Provider returned no synchronous image; response retained")
    content = image_bytes(content)
    output = job / (stage + ".png")
    atomic_write(output, content)
    with Image.open(output) as im:
        size = list(im.size)
    entry.update(status="RETURNED", image_hash=digest(content), actual_size=size,
        native_4k=size == [2160, 3840], elapsed_seconds=round(time.time()-entry["started_at"], 2))
    m["status"] = "AWAITING_HOST_REVIEW_" + stage
    write_json(job / "pilot.json", m)
    return {"image": str(output), "actual_size": size, "native_4k": entry["native_4k"],
        "status": m["status"], "calls": m["calls"]}


def download(job, root, stage):
    with exclusive(job):
        m = read_json(job / "pilot.json")
        require(m["renders"].get(stage, {}).get("status") == "RESPONSE_SAVED", "No saved pending response")
        config = read_json(root / ".local/food-pilot-provider.json")
        return _download(job, m, stage, config.get("allow_fake_dns", False))


def review(job: Path, stage: str, report: Path):
    with exclusive(job):
        m = read_json(job / "pilot.json")
        image = checked_image(job, m, stage)
        r = read_json(report)
        require(r.get("image_hash") == digest(image.read_bytes()), "Review must bind current image hash")
        require(r.get("reviewer") and r.get("viewed_actual_image") is True, "Actual host image review required")
        checks = r.get("checks", {})
        require(set(checks) == CHECKS, "Review must cover every hard check")
        for value in checks.values():
            require(value.get("result") in {"pass", "fail", "unknown"} and value.get("evidence"), "Missing review evidence")
        entry = m["renders"][stage]
        exact_canvas = entry.get("delivery_size", entry["actual_size"]) == [2160, 3840]
        passed = all(x["result"] == "pass" for x in checks.values()) and exact_canvas
        r["decision"] = "PASS" if passed else "NEEDS_REVIEW"
        r["provenance"] = "HOST_VISION_PILOT"
        m["reviews"][stage] = r
        m["status"] = stage + "_" + r["decision"]
        write_json(job / "pilot.json", m)
        return {"stage": stage, "decision": r["decision"], "provenance": r["provenance"]}


def normalize_canvas(job, stage):
    """Repair only a provider's one-column rounding error; never upscale."""
    with exclusive(job):
        m = read_json(job / "pilot.json")
        path = checked_image(job, m, stage)
        with Image.open(path) as im:
            require(im.size in {(2159, 3840), (2161, 3840)}, "Only one edge column difference is eligible")
            provider_size = list(im.size)
            if im.width == 2159:
                result = Image.new(im.mode, (2160, 3840))
                result.paste(im, (0, 0))
                result.paste(im.crop((2158, 0, 2159, 3840)), (2159, 0))
                adjustment = "One edge column extended; no resampling or upscaling"
            else:
                result = im.crop((0, 0, 2160, 3840))
                adjustment = "One outer edge column cropped; no resampling or upscaling"
        original = job / (stage + ".provider.png")
        require(not original.exists(), "Provider original already retained")
        shutil.copyfile(path, original)
        result.save(path, "PNG")
        m["renders"][stage].update(provider_original_hash=digest(original.read_bytes()),
            image_hash=digest(path.read_bytes()), delivery_size=[2160, 3840],
            canvas_adjustment=adjustment)
        m["reviews"].pop(stage, None)
        m["status"] = "AWAITING_HOST_REVIEW_" + stage
        write_json(job / "pilot.json", m)
        return {"provider_size": provider_size, "delivery_size": [2160, 3840], "upscaled": False}


def select(job: Path, winner: str, report: Path):
    with exclusive(job):
        m = read_json(job / "pilot.json")
        r = read_json(report)
        for stage in ("A", "primary", "editorial"):
            path = checked_image(job, m, stage)
            require(r.get("image_hashes", {}).get(stage) == digest(path.read_bytes()), "Comparison must bind all three images")
        require(winner in {"primary", "editorial"}, "Stage A is control, never a B winner")
        require(r.get("viewed_actual_images") is True and r.get("evidence") and r.get("reviewer"), "Actual comparison required")
        require(m["reviews"].get(winner, {}).get("decision") == "PASS", "Winner must pass host QC")
        source = checked_image(job, m, winner)
        require(m["reviews"][winner]["image_hash"] == digest(source.read_bytes()), "Winner review stale")
        shutil.copyfile(source, job / "PILOT_SELECTED_2160x3840.png")
        m.update(winner=winner, comparison=r, status="HOST_REVIEWED_PILOT_COMPLETE")
        write_json(job / "pilot.json", m)
        return {"status": m["status"], "winner": winner, "output": str(job / "PILOT_SELECTED_2160x3840.png")}
