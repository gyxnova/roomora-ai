"""AI redesigned-room image for Roomora AI (Phase 4).

Put in: backend/services/imagegen.py

IMAGE_MODE (environment variable)
    mock        (default) no network, no key. Returns the ORIGINAL photo,
                labelled image_source="mock". The app and demo never break.
    openrouter  sends the room photo and a prompt to an image-capable OpenRouter
                model and saves the result under <upload_dir>/generated/.
    cloudflare  sends the room photo to Cloudflare Workers AI image-to-image
                and saves the result under <upload_dir>/generated/.

Other environment variables (all optional):
    OPENROUTER_API_KEY   required for openrouter mode (never logged or stored)
    IMAGE_MODEL          default "sourceful/riverflow-v2.5-fast:free"
                         alternative: "x-ai/grok-imagine-image-quality:free"
    IMAGE_TIMEOUT_S      default 120
    IMAGE_DAILY_CAP      default 20 real generations per UTC day (free models are
                         rate limited, so we protect the quota)
    CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN
                         required for cloudflare mode (never logged or stored)
    CF_IMAGE_STRENGTH    default 0.6
    CF_IMAGE_DAILY_CAP   default 10 real generations per UTC day

generate_room_image() never raises. On any failure it returns ok=False with a
plain-English reason, and the plan still works without an image.
The picture is a concept, not an exact render, and the UI must say so.
"""
import base64
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
_CLOUDFLARE_URL = (
    "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/"
    "@cf/runwayml/stable-diffusion-v1-5-img2img"
)
DEFAULT_MODEL = "sourceful/riverflow-v2.5-fast:free"
GENERATED_SUBDIR = "generated"
DISCLAIMER = "AI-generated concept, not an exact render."
_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
_DATA_URL = re.compile(r"^data:image/[a-zA-Z0-9.+-]+;base64,(.+)$", re.S)


def _settings():
    return {
        "mode": os.getenv("IMAGE_MODE", "mock").strip().lower(),
        "api_key": os.getenv("OPENROUTER_API_KEY", "").strip(),
        "model": os.getenv("IMAGE_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
        "timeout": float(os.getenv("IMAGE_TIMEOUT_S", "120")),
        "daily_cap": int(os.getenv("IMAGE_DAILY_CAP", "20")),
        "cloudflare_account_id": os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip(),
        "cloudflare_api_token": os.getenv("CLOUDFLARE_API_TOKEN", "").strip(),
        "cloudflare_strength": os.getenv("CF_IMAGE_STRENGTH", "0.6"),
        "cloudflare_daily_cap": os.getenv("CF_IMAGE_DAILY_CAP", "10"),
    }


def build_prompt(style: str, item_names: list) -> str:
    items = ", ".join(n for n in item_names if n) or "a few matching pieces of furniture"
    return (
        f"Redesign this room photo in a {style} interior style. Keep the exact room "
        "layout, walls, windows, doors, floor and camera perspective. Change only the "
        f"furniture, rugs, lighting and decor, and include: {items}. "
        "Photorealistic interior design photo, natural light, no text, no watermark."
    )


def _result(ok, source, filename=None, reason=None, cached=False, model=None):
    return {
        "ok": ok, "image_source": source, "filename": filename, "cached": cached,
        "model": model, "fallback_reason": reason, "disclaimer": DISCLAIMER,
    }


def _safe_photo_path(upload_dir, photo_filename):
    """Only a plain file name inside upload_dir is accepted (no path tricks)."""
    name = os.path.basename(photo_filename or "")
    if not name or name != photo_filename or name.startswith("."):
        return None
    path = Path(upload_dir) / name
    return path if path.is_file() else None


def _daily_counter_path(gen_dir):
    return Path(gen_dir) / "_daily_count.json"


def _calls_today(gen_dir):
    try:
        data = json.loads(_daily_counter_path(gen_dir).read_text())
        if data.get("date") == datetime.now(timezone.utc).date().isoformat():
            return int(data.get("count", 0))
    except (OSError, ValueError):
        pass
    return 0


def _bump_calls(gen_dir):
    count = _calls_today(gen_dir) + 1
    try:
        _daily_counter_path(gen_dir).write_text(json.dumps(
            {"date": datetime.now(timezone.utc).date().isoformat(), "count": count}))
    except OSError:
        pass


def extract_image_bytes(body):
    """Find the generated image in an OpenRouter response. Returns bytes or None.

    The documented shape is choices[0].message.images[0].image_url.url (a data URL).
    We also accept a few nearby shapes instead of failing on a small difference.
    """
    try:
        message = body["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return None
    candidates = []
    for img in message.get("images") or []:
        if isinstance(img, dict):
            url = (img.get("image_url") or {}).get("url") if isinstance(img.get("image_url"), dict) \
                else img.get("image_url") or img.get("url")
            candidates.append(url)
    content = message.get("content")
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict):
                iu = part.get("image_url")
                candidates.append(iu.get("url") if isinstance(iu, dict) else iu)
    elif isinstance(content, str):
        candidates.append(content.strip())
    for url in candidates:
        if isinstance(url, str):
            m = _DATA_URL.match(url.strip())
            if m:
                try:
                    return base64.b64decode(m.group(1), validate=False)
                except ValueError:
                    continue
    return None


def _default_post(url, headers, payload, timeout):
    import httpx
    r = httpx.post(url, headers=headers, json=payload, timeout=timeout)
    try:
        body = r.json()
    except ValueError:
        body = {"_raw_text": r.text[:300]}
    return r.status_code, body


def _default_cloudflare_post(url, headers, payload, timeout):
    import httpx
    r = httpx.post(url, headers=headers, json=payload, timeout=timeout)
    content_type = r.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type == "application/json" or content_type.endswith("+json"):
        try:
            body = r.json()
        except ValueError:
            body = None
    else:
        body = r.content
    return r.status_code, content_type, body


def _cloudflare_photo(photo_bytes):
    """Return resized JPEG bytes and optional dimensions when Pillow is available."""
    try:
        from PIL import Image
    except ImportError:
        return photo_bytes, {}
    try:
        from io import BytesIO
        with Image.open(BytesIO(photo_bytes)) as image:
            image = image.convert("RGB")
            scale = min(1.0, 768 / max(image.size))
            width = max(8, int(round(image.width * scale / 8)) * 8)
            height = max(8, int(round(image.height * scale / 8)) * 8)
            resampling = getattr(Image, "Resampling", Image)
            image = image.resize((width, height), resampling.LANCZOS)
            output = BytesIO()
            image.save(output, format="JPEG")
        return output.getvalue(), {"width": width, "height": height}
    except Exception:
        # An unreadable photo can still be passed through for the API to reject.
        return photo_bytes, {}


def _cloudflare_image(content_type, body):
    if content_type.startswith("image/") and isinstance(body, bytes):
        return body or None
    if content_type == "application/json" or content_type.endswith("+json"):
        if isinstance(body, bytes):
            try:
                body = json.loads(body)
            except (ValueError, UnicodeDecodeError):
                return None
        elif isinstance(body, str):
            try:
                body = json.loads(body)
            except ValueError:
                return None
        if isinstance(body, dict):
            result = body.get("result")
            encoded = result.get("image") if isinstance(result, dict) else result
            if isinstance(encoded, str):
                if encoded.startswith("data:") and "," in encoded:
                    encoded = encoded.split(",", 1)[1]
                try:
                    return base64.b64decode(encoded, validate=True) or None
                except (ValueError, base64.binascii.Error):
                    return None
    return None


def _generate_cloudflare(upload_dir, photo, style, names, cfg, post):
    source = "cloudflare"
    if not cfg["cloudflare_account_id"] or not cfg["cloudflare_api_token"]:
        return _result(False, source, reason="CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN are required")
    try:
        strength = float(cfg["cloudflare_strength"])
        daily_cap = int(cfg["cloudflare_daily_cap"])
    except (TypeError, ValueError):
        return _result(False, source, reason="CF_IMAGE_STRENGTH and CF_IMAGE_DAILY_CAP must be numeric")

    gen_dir = Path(upload_dir) / GENERATED_SUBDIR
    try:
        gen_dir.mkdir(parents=True, exist_ok=True)
        photo_bytes = photo.read_bytes()
        key = hashlib.sha256(
            f"{photo_bytes.hex()}|cloudflare|{style}|{'|'.join(names)}|{strength}".encode()
        ).hexdigest()[:24]
        out = gen_dir / f"{key}.png"
        rel = f"{GENERATED_SUBDIR}/{out.name}"
        if out.is_file():
            return _result(True, source, filename=rel, cached=True)
        if _calls_today(gen_dir) >= daily_cap:
            return _result(False, source,
                           reason=f"daily limit reached ({daily_cap})")

        encoded_photo, dimensions = _cloudflare_photo(photo_bytes)
        items = ", ".join(names) or "a few matching pieces of furniture"
        payload = {
            "prompt": (
                f"an interior design photo of a {style} room with {items}, "
                "same room layout, natural light, photorealistic."
            ),
            "negative_prompt": "blurry, distorted, text, watermark, people",
            "image_b64": base64.b64encode(encoded_photo).decode("ascii"),
            "strength": strength,
            "num_steps": 20,
            "guidance": 7.5,
            **dimensions,
        }
        url = _CLOUDFLARE_URL.format(account_id=cfg["cloudflare_account_id"])
        headers = {
            "Authorization": f"Bearer {cfg['cloudflare_api_token']}",
            "Content-Type": "application/json",
        }
        _bump_calls(gen_dir)
        try:
            response = (post or _default_cloudflare_post)(url, headers, payload, cfg["timeout"])
        except Exception as exc:
            return _result(False, source, reason=f"network error: {type(exc).__name__}")

        if len(response) == 3:
            status, content_type, body = response
        else:
            status, body = response
            content_type = "application/json" if isinstance(body, dict) else ""
        if status == 429:
            return _result(False, source, reason="rate limited by Cloudflare (429); try later")
        if not (200 <= status < 300):
            return _result(False, source, reason=f"Cloudflare status {status}")
        image = _cloudflare_image(str(content_type).lower(), body)
        if not image:
            return _result(False, source, reason="Cloudflare did not return an image")
        out.write_bytes(image)
        return _result(True, source, filename=rel)
    except Exception as exc:
        return _result(False, source, reason=f"image generation error: {type(exc).__name__}")


def generate_room_image(upload_dir, photo_filename, style, item_names, post=None):
    """Make (or reuse) a redesigned-room image. Never raises.

    Returns a dict: ok, image_source ("mock" | "openrouter" | "cloudflare" | "none"), filename
    (relative to upload_dir, e.g. "generated/ab12.png" or the original photo name),
    cached, model, fallback_reason, disclaimer.
    """
    cfg = _settings()
    photo = _safe_photo_path(upload_dir, photo_filename)
    if photo is None:
        return _result(False, "none", reason="photo not found")

    if cfg["mode"] == "cloudflare":
        try:
            names = sorted(n for n in item_names if n)
            return _generate_cloudflare(upload_dir, photo, style, names, cfg, post)
        except Exception as exc:
            return _result(False, "cloudflare", reason=f"image generation error: {type(exc).__name__}")

    if cfg["mode"] != "openrouter":
        return _result(True, "mock", filename=photo.name, model=None,
                       reason="IMAGE_MODE is mock: showing the original photo")

    if not cfg["api_key"]:
        return _result(False, "none", reason="OPENROUTER_API_KEY is not set")

    gen_dir = Path(upload_dir) / GENERATED_SUBDIR
    gen_dir.mkdir(parents=True, exist_ok=True)
    names = sorted(n for n in item_names if n)
    key = hashlib.sha256(
        f"{photo.read_bytes().hex()}|{style}|{'|'.join(names)}|{cfg['model']}".encode()
    ).hexdigest()[:24]
    out = gen_dir / f"{key}.png"
    rel = f"{GENERATED_SUBDIR}/{out.name}"
    if out.is_file():
        return _result(True, "openrouter", filename=rel, cached=True, model=cfg["model"])

    if _calls_today(gen_dir) >= cfg["daily_cap"]:
        return _result(False, "none", reason=f"daily image limit reached ({cfg['daily_cap']})")

    mime = _MIME.get(photo.suffix.lower(), "image/jpeg")
    data_url = f"data:{mime};base64,{base64.b64encode(photo.read_bytes()).decode()}"
    payload = {
        "model": cfg["model"],
        "modalities": ["image", "text"],
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": build_prompt(style, names)},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        }],
    }
    headers = {"Authorization": f"Bearer {cfg['api_key']}", "Content-Type": "application/json"}
    post = post or _default_post

    _bump_calls(gen_dir)  # count the attempt even if it fails: the quota is spent
    try:
        status, body = post(OPENROUTER_URL, headers, payload, cfg["timeout"])
    except Exception as exc:  # timeout, DNS, ...
        return _result(False, "none", reason=f"network error: {type(exc).__name__}",
                       model=cfg["model"])
    if status == 429:
        return _result(False, "none", reason="rate limited by OpenRouter (429); try later",
                       model=cfg["model"])
    if not (200 <= status < 300):
        err = ""
        if isinstance(body, dict):
            e = body.get("error")
            err = (e.get("message") if isinstance(e, dict) else str(e or ""))[:120]
        return _result(False, "none", reason=f"OpenRouter status {status}: {err}".strip(),
                       model=cfg["model"])

    image = extract_image_bytes(body)
    if not image or len(image) < 100:
        return _result(False, "none", reason="the model did not return an image",
                       model=cfg["model"])
    out.write_bytes(image)
    return _result(True, "openrouter", filename=rel, model=cfg["model"])
