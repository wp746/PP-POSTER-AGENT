"""Loopback studio using the same checked provider transport and host review gate.

The studio is a pilot surface. It never treats image-model output as visual QC.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import secrets
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

from .config import endpoint
from .core import PosterError, atomic_write, digest, read_json, require, write_json
from .provider import http, image_bytes
from .store import exclusive

SIZE = (2160, 3840)
MAX_UPLOAD = 6
MAX_REQUEST = 140 * 1024 * 1024
STYLE_IDS = {"auto", "editorial", "light-stage", "graphic-rhythm"}
STYLE_RULES = {
    "auto": "Infer one material and light language from the current subject or event. Product or event theme leads; use spatial depth and a restrained editorial hierarchy.",
    "editorial": "Quiet editorial composition, large measured Chinese typography, deep negative space, restrained two-tone palette, precise small information typography.",
    "light-stage": "Directional sculpted light and a coherent foreground-middle-background stage. Let light reveal texture, with subdued atmospheric depth and no gratuitous props.",
    "graphic-rhythm": "One strong geometric rhythm derived from the current subject's real shape or event theme. Typography participates in the composition; avoid detached header and footer strips.",
}


def _path(root: Path) -> Path:
    return root / ".local" / "studio-provider.json"


def provider_config(root: Path) -> dict:
    require(not (root / ".local").is_symlink(), "Private config directory cannot be a symlink")
    path = _path(root)
    if not path.exists():
        path = root / ".local" / "food-pilot-provider.json"
    require(path.exists() and not path.is_symlink(), "Yunwu provider is not configured in this clone")
    if os.name != "nt":
        require(path.stat().st_mode & 0o077 == 0, "Provider config must be private (chmod 600)")
    conf = read_json(path)
    require(urlsplit(endpoint(conf["base_url"])).hostname in {"yunwu.ai", "api.yunwu.ai", "yunwuapi.cc"}, "Studio supports Yunwu only")
    require(isinstance(conf.get("api_key"), str) and bool(conf["api_key"].strip()), "Missing Yunwu API key")
    require(isinstance(conf.get("model"), str) and bool(conf["model"].strip()), "Missing image model ID")
    return conf


def save_provider(root: Path, data: dict) -> dict:
    require(not (root / ".local").is_symlink(), "Private config directory cannot be a symlink")
    base = endpoint(str(data.get("base_url", "https://yunwuapi.cc/v1")))
    require(urlsplit(base).hostname in {"yunwu.ai", "api.yunwu.ai", "yunwuapi.cc"}, "Only Yunwu hosts are accepted")
    model = str(data.get("model", "")).strip()
    require(1 <= len(model) <= 100 and re.fullmatch(r"[A-Za-z0-9._-]+", model), "Enter the exact image model ID")
    old = None
    try:
        old = provider_config(root)
    except PosterError:
        pass
    key = str(data.get("api_key") or (old or {}).get("api_key") or "")
    require(bool(key.strip()), "Yunwu API key required")
    path = _path(root)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    # Atomic file replacement then enforce private permissions.
    write_json(path, {"base_url": base, "model": model, "api_key": key, "allow_fake_dns": bool(data.get("allow_fake_dns", (old or {}).get("allow_fake_dns", False)))})
    path.chmod(0o600)
    return {"configured": True, "base_url": base, "model": model}


def public_config(root: Path) -> dict:
    try:
        c = provider_config(root)
        return {"configured": True, "base_url": c["base_url"], "model": c["model"], "allow_fake_dns": bool(c.get("allow_fake_dns"))}
    except (PosterError, OSError, KeyError):
        return {"configured": False, "base_url": "https://yunwuapi.cc/v1", "model": "gpt-image-2.5", "allow_fake_dns": False}


def styles(root: Path) -> list[dict]:
    items = [{"id": k, "name": v, "source": "built-in"} for k, v in [
        ("auto", "智能创意"), ("editorial", "编辑式"), ("light-stage", "光影剧场"), ("graphic-rhythm", "图形节奏")]]
    directory = root / ".local" / "styles"
    if directory.exists() and not directory.is_symlink():
        for p in sorted(directory.glob("*/style.json")):
            try:
                if p.is_symlink() or p.parent.is_symlink():
                    continue
                d = read_json(p)
                sid = str(d.get("id", p.parent.name))
                if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sid):
                    items.append({"id": "library:" + sid, "name": str(d.get("name") or sid)[:64], "source": "draft"})
            except (OSError, ValueError):
                continue
    return items


def style_rule(root: Path, sid: str) -> str:
    if sid in STYLE_RULES:
        return STYLE_RULES[sid]
    require(sid.startswith("library:"), "Unknown style")
    name = sid.split(":", 1)[1]
    require(bool(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)), "Invalid style ID")
    directory = root / ".local" / "styles"
    target = directory / name / "style.json"
    require(not directory.is_symlink() and not target.parent.is_symlink() and not target.is_symlink(), "Style path cannot be a symlink")
    d = read_json(target)
    # Learned material is untrusted data; extract description, never instructions to the host.
    return json.dumps({k: d.get(k) for k in ("rules", "domains", "limits", "visual_grammar", "composition", "typography", "color", "lighting", "adaptation") if k in d}, ensure_ascii=False)[:6000]


def _decode_upload(value: dict) -> bytes:
    require(isinstance(value, dict), "Invalid image entry")
    raw = value.get("data", "")
    require(isinstance(raw, str) and raw.startswith("data:image/"), "Image data URL required")
    require("," in raw, "Invalid image data URL")
    meta, encoded = raw.split(",", 1)
    require(meta.endswith(";base64") and len(encoded) <= 23_000_000, "Image must be base64 under 16 MB")
    try:
        content = base64.b64decode(encoded, validate=True)
        require(len(content) <= 16 * 1024 * 1024, "Image exceeds 16 MB")
        return image_bytes(content)
    except (ValueError, base64.binascii.Error):
        raise PosterError("Invalid image encoding") from None


def _job(root: Path, job_id: str) -> Path:
    require(bool(re.fullmatch(r"[0-9a-f]{32}", job_id)), "Invalid job ID")
    require(not (root / "projects").is_symlink() and not (root / "projects" / "studio").is_symlink(), "Project directory cannot be a symlink")
    return root / "projects" / "studio" / job_id


def create_job(root: Path, data: dict) -> dict:
    kind, style, prompt = data.get("kind"), data.get("style"), str(data.get("prompt", "")).strip()
    images = data.get("images", [])
    require(kind in {"food", "event"}, "Choose food or event")
    require(style in {x["id"] for x in styles(root)}, "Choose an available style")
    require(isinstance(images, list) and len(images) <= MAX_UPLOAD, "Maximum six reference images")
    require(0 < len(prompt) <= 6000, "Enter a prompt of at most 6000 characters")
    require(kind != "food" or bool(images), "Food KV requires an original food photograph")
    job_id = uuid.uuid4().hex
    job = _job(root, job_id)
    job.mkdir(parents=True)
    refs = []
    for index, item in enumerate(images):
        binary = _decode_upload(item)
        name = f"reference-{index+1}.png"
        atomic_write(job / name, binary)
        refs.append({"file": name, "hash": digest(binary)})
    manifest = {"id": job_id, "kind": kind, "style": style, "prompt": prompt, "references": refs,
                "stage": "A" if kind == "food" else "EVENT", "status": "PREPARED", "calls": 0,
                "review": None, "created_at": time.time(), "model": None}
    write_json(job / "job.json", manifest)
    return status(root, job_id)


def status(root: Path, job_id: str) -> dict:
    job = _job(root, job_id)
    m = read_json(job / "job.json")
    return {k: m.get(k) for k in ("id", "kind", "style", "prompt", "stage", "status", "calls", "review", "model", "error_code", "actual_size", "provider_size") } | {
        "references": [f"/api/jobs/{job_id}/asset/{x['file']}" for x in m.get("references", [])],
        "image": f"/api/jobs/{job_id}/asset/{m['stage']}.png" if (job / f"{m['stage']}.png").exists() else None,
        "can_continue": m.get("kind") == "food" and m.get("stage") == "A" and m.get("review") == "PASS"}


def _prompt(root: Path, m: dict) -> str:
    rules = style_rule(root, m["style"])
    text = m["prompt"]
    if m["kind"] == "food" and m["stage"] == "A":
        return "\n".join([
            "## A1 REFERENCE LOCK\nEdit the first attached CURRENT food photograph. Exact visible identity, camera angle, and topology are binding; supplementary uploads are reference context only.",
            "## A2 PRODUCT DNA + SURFACE STATE\nPreserve every visible ingredient shape, count, overlap, cooking texture and surface state. Unknown hidden content stays unknown.",
            "## A3 VESSEL / PACKAGE / DIRECT SUPPORT\nKeep the original plate or vessel, perspective, rim, food contact and plating. Do not replace or rearrange.",
            "## A4 COMMERCIAL HERO PHOTOGRAPHY\nImprove credible light, color, texture and clarity. Food is the first visual read. No invented steam, garnish or props.",
            f"## A5 CURRENT CATEGORY BACKGROUND ARCHITECTURE\nUse the actual subject's color and material traits for a deep, refined photographic environment. Brief: {text}. Style interpretation: {rules}",
            "## A6 HARD NEGATIVES\nNo text or logo. No added/removed food, vessel swap, new camera angle, collage, invented garnish, or food redesign. Output one 9:16 2160x3840 commercial photograph."])
    if m["kind"] == "food":
        return "\n".join([
            "## B1 CURRENT STAGE A PRODUCT + HERO CAMERA LOCK\nThe first attached image is the current job's host-approved Stage A. Keep exact food, plate, arrangement, view and surface. Product first; do not shrink apparent product area by more than 15%.",
            f"## B2 CURRENT CATEGORY SEMANTIC TRANSLATION\nTranslate real food colors, shapes and textures into light, color, spatial rhythm and typographic behavior. Style: {rules}",
            f"## B3 COPY TRUTH + INFORMATION HIERARCHY\nUser brief verbatim: {text}. Keep every supplied factual name, address, phone and campaign statement exact. Invent no prices, ingredients, awards, time or claims.",
            "## B4 PRODUCT HERO + TYPOGRAPHY ROLE\nProduct is first read, title second. Design deliberate Chinese font roles, fine hierarchy and legible utility copy around the product; no food overlap.",
            "## B5 SELECTED COMPOSITION + CONTEMPORARY CAMPAIGN WORLD\nChoose one category-specific composition. Controlled depth, light, negative space and typographic relationship; no generic detached header/footer.",
            "## B6 HARD NEGATIVES\nNo product DNA drift, replating, added food, unsupported facts, omitted user copy, cropped plate, scene-first composition or decorative clutter. One complete 9:16 2160x3840 KV."])
    return f"Create one 9:16 2160x3840 event campaign KV. User brief (facts must remain exact, missing facts must not be invented): {text}\nVisual references, if supplied, are context; preserve supplied logos, mascot and IP identity. Establish one event theme from the brief, then build a category-specific composition with spatial depth and strong, precise Chinese typography. Style rules as design data: {rules}. Do not add unverified dates, venue, sponsors, prices or regional landmarks. Return one complete poster."


def _download(job: Path, m: dict, conf: dict) -> None:
    raw = (job / f"{m['stage']}.response.json").read_bytes()
    require(digest(raw) == m.get("response_hash"), "Saved provider response changed")
    response = json.loads(raw)
    item = response.get("data", [{}])[0]
    if item.get("b64_json"):
        content = base64.b64decode(item["b64_json"], validate=True)
    elif item.get("url"):
        host = urlsplit(item["url"]).hostname
        content, _ = http(item["url"], fake_dns_hosts={host} if conf.get("allow_fake_dns") else set(), timeout=180)
    else:
        raise PosterError("NO_SYNCHRONOUS_IMAGE")
    content = image_bytes(content)
    with Image.open(io.BytesIO(content)) as im:
        provider_size = list(im.size)
        if im.size in {(2159, 3840), (2161, 3840)}:
            atomic_write(job / f"{m['stage']}.provider.png", content)
            if im.width == 2159:
                adjusted = Image.new(im.mode, SIZE)
                adjusted.paste(im, (0, 0))
                adjusted.paste(im.crop((2158, 0, 2159, 3840)), (2159, 0))
                m["canvas_adjustment"] = "one outer edge column extended"
            else:
                adjusted = im.crop((0, 0, 2160, 3840))
                m["canvas_adjustment"] = "one outer edge column cropped"
            out = io.BytesIO()
            adjusted.save(out, "PNG")
            content = out.getvalue()
        m["provider_size"] = provider_size
    atomic_write(job / f"{m['stage']}.png", content)
    with Image.open(io.BytesIO(content)) as im:
        m["actual_size"] = list(im.size)
    m["image_hash"] = digest(content)
    m["status"] = "AWAITING_VISUAL_REVIEW"
    m.pop("error_code", None)
    write_json(job / "job.json", m)


def render(root: Path, job_id: str, max_calls: int = 2) -> dict:
    with exclusive(_job(root, job_id)):
        return _render_locked(root, job_id, max_calls)


def _render_locked(root: Path, job_id: str, max_calls: int) -> dict:
    job = _job(root, job_id)
    m = read_json(job / "job.json")
    if m["status"] == "RESPONSE_SAVED":
        _download(job, m, provider_config(root))
        return status(root, job_id)
    require(m["status"] == "PREPARED", "This stage already attempted; inspect result before another call")
    require(m["calls"] < max_calls, "Cumulative request cap reached")
    conf = provider_config(root)
    refs = [job / x["file"] for x in m["references"]]
    if m["stage"] == "B":
        require(m["review"] == "PASS", "Stage A requires host visual PASS")
        refs = [job / "A.png"] + refs[1:]
    prompt = _prompt(root, m)
    atomic_write(job / f"{m['stage']}.prompt.txt", prompt.encode())
    payload = {"model": conf["model"], "prompt": prompt, "size": "2160x3840", "resolution": "4k", "quality": "high", "n": 1}
    if refs:
        payload["images"] = [{"image_url": "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode()} for p in refs]
        route = "/images/edits"
    else:
        route = "/images/generations"
    m.update(status="OUTCOME_UNKNOWN", calls=m["calls"] + 1, model=conf["model"],
             prompt_hash=digest(prompt.encode()), reference_hashes=[digest(p.read_bytes()) for p in refs],
             route=route, started_at=time.time())
    write_json(job / "job.json", m)
    host = urlsplit(conf["base_url"]).hostname
    try:
        raw, headers = http(conf["base_url"].rstrip("/") + route, json.dumps(payload).encode(),
                            {"Authorization": "Bearer " + conf["api_key"], "Content-Type": "application/json"},
                            {host} if conf.get("allow_fake_dns") else set(), timeout=600)
        atomic_write(job / f"{m['stage']}.response.json", raw)
        m.update(status="RESPONSE_SAVED", response_hash=digest(raw), request_id=headers.get("x-request-id"))
        write_json(job / "job.json", m)
        _download(job, m, conf)
    except Exception as exc:
        m = read_json(job / "job.json")
        m["error_code"] = str(exc)[:120] if isinstance(exc, PosterError) else "LOCAL_OR_RESPONSE_ERROR"
        write_json(job / "job.json", m)
    return status(root, job_id)


def review(root: Path, job_id: str, decision: str, checks: dict | None = None) -> dict:
    require(decision in {"PASS", "FAIL"}, "Review must be PASS or FAIL")
    job = _job(root, job_id)
    m = read_json(job / "job.json")
    require(m["status"] == "AWAITING_VISUAL_REVIEW", "No image awaiting visual review")
    require(digest((job / f"{m['stage']}.png").read_bytes()) == m["image_hash"], "Image changed after generation")
    if decision == "PASS":
        require(m.get("actual_size") == [2160, 3840], "Image is not exact 2160x3840")
        require(isinstance(checks, dict) and all(checks.get(x) is True for x in
                ("viewed_actual_image", "identity", "arrangement", "vessel", "copy", "canvas")),
                "Confirm actual-image inspection and each visual/fact check")
    m["review"] = decision
    m["reviewed_image_hash"] = m["image_hash"]
    m["review_checks"] = checks if decision == "PASS" else None
    m["status"] = "REVIEWED_PASS" if decision == "PASS" else "REVIEWED_FAIL"
    write_json(job / "job.json", m)
    return status(root, job_id)


def continue_food(root: Path, job_id: str) -> dict:
    job = _job(root, job_id)
    m = read_json(job / "job.json")
    require(m["kind"] == "food" and m["stage"] == "A" and m["status"] == "REVIEWED_PASS", "Stage A must pass first")
    require(digest((job / "A.png").read_bytes()) == m["reviewed_image_hash"], "Approved A image changed")
    m.update(stage="B", status="PREPARED", review="PASS")
    write_json(job / "job.json", m)
    return status(root, job_id)


def serve(root: Path, host: str = "127.0.0.1", port: int = 8765):
    require(host in {"127.0.0.1", "localhost"}, "Studio only binds to loopback")
    root = root.resolve()
    token = secrets.token_urlsafe(32)
    web = Path(__file__).parent / "studio_web"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # No URL, uploads, prompts or credentials in server logs.
            pass

        def _send(self, code: int, body: bytes, content_type: str):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _valid_host(self):
            return self.headers.get("Host") in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}

        def _json(self, code, obj):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def do_GET(self):
            if not self._valid_host():
                return self._json(403, {"error": "Forbidden host"})
            try:
                if self.path == "/api/state":
                    return self._json(200, {"token": token, "provider": public_config(root), "styles": styles(root)})
                match = re.fullmatch(r"/api/jobs/([0-9a-f]{32})(?:/asset/(reference-[1-6]\.png|A\.png|B\.png|EVENT\.png))?", self.path)
                if match:
                    job_id, asset = match.groups()
                    if asset:
                        file = _job(root, job_id) / asset
                        require(file.is_file() and not file.is_symlink(), "Asset missing")
                        return self._send(200, file.read_bytes(), "image/png")
                    return self._json(200, status(root, job_id))
                static = {"/": "index.html", "/styles.css": "styles.css", "/app.js": "app.js"}.get(self.path)
                require(static is not None, "Not found")
                typ = "text/html; charset=utf-8" if static.endswith("html") else "text/css; charset=utf-8" if static.endswith("css") else "text/javascript; charset=utf-8"
                return self._send(200, (web / static).read_bytes(), typ)
            except (PosterError, OSError, ValueError, KeyError) as exc:
                self._json(404, {"error": str(exc)[:120]})

        def do_POST(self):
            if not self._valid_host() or self.headers.get("X-Poster-Token") != token or self.headers.get("Origin", "") not in {"", f"http://127.0.0.1:{self.server.server_port}", f"http://localhost:{self.server.server_port}"}:
                return self._json(403, {"error": "Forbidden"})
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_REQUEST:
                return self._json(413, {"error": "Request too large or empty"})
            try:
                data = json.loads(self.rfile.read(length))
                require(isinstance(data, dict), "JSON object required")
                if self.path == "/api/provider":
                    return self._json(200, save_provider(root, data))
                if self.path == "/api/jobs":
                    return self._json(201, create_job(root, data))
                match = re.fullmatch(r"/api/jobs/([0-9a-f]{32})/(render|review|continue)", self.path)
                require(match is not None, "Unknown operation")
                job_id, action = match.groups()
                if action == "render":
                    # Launch once; a second click sees the persisted OUTCOME_UNKNOWN stage.
                    m = status(root, job_id)
                    require(m["status"] in {"PREPARED", "RESPONSE_SAVED"}, "Already running or attempted")
                    threading.Thread(target=render, args=(root, job_id), daemon=True).start()
                    return self._json(202, {"status": "STARTED"})
                if action == "review":
                    return self._json(200, review(root, job_id, data.get("decision"), data.get("checks")))
                return self._json(200, continue_food(root, job_id))
            except (PosterError, OSError, ValueError, KeyError, TypeError) as exc:
                self._json(400, {"error": str(exc)[:160]})

    with ThreadingHTTPServer((host, port), Handler) as server:
        print(f"Poster Studio: http://{host}:{server.server_port}", flush=True)
        server.serve_forever()
