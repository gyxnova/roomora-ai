"""Route tests for POST /api/image. Put in: backend/tests/test_image_route.py
The image generator is replaced by a fake: no network, no key."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402

client = TestClient(main.app)


def fake_ok(upload_dir, photo_filename, style, item_names, post=None):
    return {"ok": True, "image_source": "openrouter", "filename": "generated/abc.png",
            "cached": False, "model": "m", "fallback_reason": None,
            "disclaimer": "AI-generated concept, not an exact render."}


def test_image_route_returns_url(monkeypatch):
    seen = {}

    def spy(upload_dir, photo_filename, style, item_names, post=None):
        seen.update(photo=photo_filename, style=style, items=item_names)
        return fake_ok(upload_dir, photo_filename, style, item_names)
    monkeypatch.setattr(main.imagegen, "generate_room_image", spy)
    r = client.post("/api/image", json={"photo_filename": "a.jpg", "style": " Modern ",
                                        "items": ["Sofa", "Rug"]})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] and body["image_url"] == "/uploads/generated/abc.png"
    assert seen == {"photo": "a.jpg", "style": "modern", "items": ["Sofa", "Rug"]}


def test_image_route_rejects_unknown_style():
    r = client.post("/api/image", json={"photo_filename": "a.jpg", "style": "gothic", "items": []})
    assert r.status_code == 422


def test_image_route_unknown_photo_is_404(monkeypatch):
    monkeypatch.setattr(main.imagegen, "generate_room_image",
                        lambda *a, **k: {"ok": False, "image_source": "none", "filename": None,
                                         "fallback_reason": "photo not found"})
    r = client.post("/api/image", json={"photo_filename": "nope.jpg", "style": "modern", "items": []})
    assert r.status_code == 404


def test_image_failure_is_a_200_with_reason_not_a_crash(monkeypatch):
    monkeypatch.setattr(main.imagegen, "generate_room_image",
                        lambda *a, **k: {"ok": False, "image_source": "none", "filename": None,
                                         "fallback_reason": "rate limited by OpenRouter (429); try later"})
    r = client.post("/api/image", json={"photo_filename": "a.jpg", "style": "modern", "items": []})
    assert r.status_code == 200 and r.json()["ok"] is False and "image_url" not in r.json()
