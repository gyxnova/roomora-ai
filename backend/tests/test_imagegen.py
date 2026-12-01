"""Tests for services/imagegen.py. Put in: backend/tests/test_imagegen.py
No real network and no real key: the HTTP call is replaced by a fake."""
import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from services import imagegen  # noqa: E402

FAKE_KEY = "sk-or-test-123"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 200
DATA_URL = "data:image/png;base64," + base64.b64encode(PNG).decode()
GOOD = {"choices": [{"message": {"content": "ok",
                                 "images": [{"type": "image_url", "image_url": {"url": DATA_URL}}]}}]}


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    (tmp_path / "room.jpg").write_bytes(b"fake-jpeg-bytes")
    monkeypatch.setenv("IMAGE_MODE", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    monkeypatch.delenv("IMAGE_MODEL", raising=False)
    monkeypatch.delenv("IMAGE_DAILY_CAP", raising=False)
    return tmp_path


def make_post(status=200, body=GOOD, calls=None, raises=None):
    def _post(url, headers, payload, timeout):
        if calls is not None:
            calls.append((url, headers, payload))
        if raises:
            raise raises
        return status, body
    return _post


def gen(uploads, post, **kw):
    return imagegen.generate_room_image(
        uploads, kw.get("photo", "room.jpg"), kw.get("style", "modern"),
        kw.get("items", ["Luna 3-Seater Sofa", "Wool Area Rug"]), post=post)


def test_mock_mode_returns_original_and_never_calls_network(uploads, monkeypatch):
    monkeypatch.setenv("IMAGE_MODE", "mock")
    r = gen(uploads, make_post(raises=AssertionError("no network in mock mode")))
    assert r["ok"] and r["image_source"] == "mock" and r["filename"] == "room.jpg"
    assert r["disclaimer"].startswith("AI-generated concept")


def test_default_mode_is_mock(uploads, monkeypatch):
    monkeypatch.delenv("IMAGE_MODE", raising=False)
    assert gen(uploads, make_post(raises=AssertionError("x")))["image_source"] == "mock"


def test_success_saves_png_and_sends_expected_request(uploads):
    calls = []
    r = gen(uploads, make_post(calls=calls))
    assert r["ok"] and r["image_source"] == "openrouter" and r["cached"] is False
    assert r["filename"].startswith("generated/") and r["filename"].endswith(".png")
    assert (uploads / r["filename"]).read_bytes() == PNG
    url, headers, payload = calls[0]
    assert url == imagegen.OPENROUTER_URL
    assert headers["Authorization"] == f"Bearer {FAKE_KEY}"
    assert payload["model"] == imagegen.DEFAULT_MODEL
    assert payload["modalities"] == ["image", "text"]
    parts = payload["messages"][0]["content"]
    assert "modern" in parts[0]["text"] and "Luna 3-Seater Sofa" in parts[0]["text"]
    assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_key_is_never_written_to_disk(uploads):
    gen(uploads, make_post())
    for f in uploads.rglob("*"):
        if f.is_file():
            assert FAKE_KEY.encode() not in f.read_bytes()


def test_same_request_is_cached_and_costs_no_second_call(uploads):
    calls = []
    first = gen(uploads, make_post(calls=calls))
    second = gen(uploads, make_post(calls=calls))
    assert len(calls) == 1 and second["cached"] is True and second["filename"] == first["filename"]


def test_different_style_makes_a_new_image(uploads):
    calls = []
    gen(uploads, make_post(calls=calls), style="modern")
    gen(uploads, make_post(calls=calls), style="japanese")
    assert len(calls) == 2


def test_alternative_response_shape_is_accepted(uploads):
    body = {"choices": [{"message": {"content": [
        {"type": "text", "text": "here"},
        {"type": "image_url", "image_url": {"url": DATA_URL}}]}}]}
    assert gen(uploads, make_post(body=body))["ok"]


def test_rate_limit_falls_back_with_reason(uploads):
    r = gen(uploads, make_post(status=429, body={"error": {"message": "slow down"}}))
    assert not r["ok"] and r["image_source"] == "none" and "429" in r["fallback_reason"]


def test_server_error_falls_back(uploads):
    r = gen(uploads, make_post(status=500, body={"error": {"message": "boom"}}))
    assert not r["ok"] and "500" in r["fallback_reason"]


def test_response_without_image_falls_back(uploads):
    r = gen(uploads, make_post(body={"choices": [{"message": {"content": "sorry"}}]}))
    assert not r["ok"] and "did not return an image" in r["fallback_reason"]


def test_timeout_never_raises(uploads):
    r = gen(uploads, make_post(raises=TimeoutError("t")))
    assert not r["ok"] and "network error" in r["fallback_reason"]


def test_missing_key_means_no_call(uploads, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    r = gen(uploads, make_post(raises=AssertionError("must not call")))
    assert not r["ok"] and "not set" in r["fallback_reason"]


def test_daily_cap_blocks_new_calls(uploads, monkeypatch):
    monkeypatch.setenv("IMAGE_DAILY_CAP", "1")
    calls = []
    gen(uploads, make_post(calls=calls), style="modern")
    r = gen(uploads, make_post(calls=calls), style="luxury")
    assert len(calls) == 1 and not r["ok"] and "daily" in r["fallback_reason"]


def test_failed_attempt_still_counts_toward_cap(uploads, monkeypatch):
    monkeypatch.setenv("IMAGE_DAILY_CAP", "1")
    gen(uploads, make_post(status=500, body={}), style="modern")
    calls = []
    r = gen(uploads, make_post(calls=calls), style="luxury")
    assert calls == [] and "daily" in r["fallback_reason"]


@pytest.fixture
def cloudflare_uploads(uploads, monkeypatch):
    monkeypatch.setenv("IMAGE_MODE", "cloudflare")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "account-test")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "cf-test-token")
    monkeypatch.setenv("CF_IMAGE_STRENGTH", "0.6")
    monkeypatch.setenv("CF_IMAGE_DAILY_CAP", "10")
    return uploads


def make_cloudflare_post(status=200, content_type="image/png", body=PNG, calls=None, raises=None):
    def _post(url, headers, payload, timeout):
        if calls is not None:
            calls.append((url, headers, payload, timeout))
        if raises:
            raise raises
        return status, content_type, body
    return _post


def test_cloudflare_success_with_image_bytes_and_expected_payload(cloudflare_uploads):
    calls = []
    result = gen(cloudflare_uploads, make_cloudflare_post(calls=calls))
    assert result["ok"] and result["image_source"] == "cloudflare"
    assert result["filename"].startswith("generated/") and result["filename"].endswith(".png")
    assert (cloudflare_uploads / result["filename"]).read_bytes() == PNG
    url, headers, payload, _ = calls[0]
    assert url == imagegen._CLOUDFLARE_URL.format(account_id="account-test")
    assert headers["Authorization"] == "Bearer cf-test-token"
    assert payload["prompt"] == (
        "an interior design photo of a modern room with Luna 3-Seater Sofa, "
        "Wool Area Rug, same room layout, natural light, photorealistic."
    )
    assert payload["negative_prompt"] == "blurry, distorted, text, watermark, people"
    assert payload["strength"] == 0.6
    assert payload["num_steps"] == 20 and payload["guidance"] == 7.5
    assert base64.b64decode(payload["image_b64"]) == b"fake-jpeg-bytes"


def test_cloudflare_success_with_json_base64(cloudflare_uploads):
    body = {"result": {"image": base64.b64encode(PNG).decode("ascii")}}
    result = gen(cloudflare_uploads, make_cloudflare_post(
        content_type="application/json", body=body))
    assert result["ok"] and result["image_source"] == "cloudflare"
    assert (cloudflare_uploads / result["filename"]).read_bytes() == PNG


def test_cloudflare_cache_hit_makes_no_second_call(cloudflare_uploads):
    calls = []
    post = make_cloudflare_post(calls=calls)
    first = gen(cloudflare_uploads, post)
    second = gen(cloudflare_uploads, post)
    assert len(calls) == 1
    assert second["cached"] is True and second["filename"] == first["filename"]


@pytest.mark.parametrize("missing", ["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"])
def test_cloudflare_missing_credentials_do_not_call_http(cloudflare_uploads, monkeypatch, missing):
    monkeypatch.setenv(missing, "")
    result = gen(cloudflare_uploads, make_cloudflare_post(raises=AssertionError("must not call")))
    assert not result["ok"] and result["image_source"] == "cloudflare"
    assert "required" in result["fallback_reason"]


def test_cloudflare_rate_limit_and_server_error(cloudflare_uploads):
    limited = gen(cloudflare_uploads, make_cloudflare_post(status=429, content_type="application/json",
                                                            body={}), style="modern")
    failed = gen(cloudflare_uploads, make_cloudflare_post(status=500, content_type="application/json",
                                                           body={}), style="luxury")
    assert not limited["ok"] and "429" in limited["fallback_reason"]
    assert not failed["ok"] and "500" in failed["fallback_reason"]


def test_cloudflare_timeout_never_raises(cloudflare_uploads):
    result = gen(cloudflare_uploads, make_cloudflare_post(raises=TimeoutError("timeout")))
    assert not result["ok"] and "network error" in result["fallback_reason"]


def test_cloudflare_daily_cap_counts_failed_attempts(cloudflare_uploads, monkeypatch):
    monkeypatch.setenv("CF_IMAGE_DAILY_CAP", "1")
    failed = gen(cloudflare_uploads, make_cloudflare_post(status=500, content_type="application/json",
                                                           body={}), style="modern")
    calls = []
    capped = gen(cloudflare_uploads, make_cloudflare_post(calls=calls), style="luxury")
    assert not failed["ok"]
    assert calls == [] and not capped["ok"] and "daily limit reached" in capped["fallback_reason"]


def test_cloudflare_token_is_never_written_to_disk(cloudflare_uploads):
    gen(cloudflare_uploads, make_cloudflare_post())
    for file_path in cloudflare_uploads.rglob("*"):
        if file_path.is_file():
            assert b"cf-test-token" not in file_path.read_bytes()


def test_cloudflare_resizes_photo_when_pillow_is_available(cloudflare_uploads, monkeypatch):
    Image = pytest.importorskip("PIL.Image")
    from io import BytesIO

    source = BytesIO()
    Image.new("RGB", (1024, 512), "white").save(source, format="JPEG")
    (cloudflare_uploads / "large.jpg").write_bytes(source.getvalue())
    calls = []
    result = gen(cloudflare_uploads, make_cloudflare_post(calls=calls), photo="large.jpg")
    assert result["ok"]
    _, _, payload, _ = calls[0]
    assert payload["width"] == 768 and payload["height"] % 8 == 0
    assert payload["height"] <= 768
    resized = Image.open(BytesIO(base64.b64decode(payload["image_b64"])))
    assert resized.format == "JPEG" and resized.size == (payload["width"], payload["height"])


@pytest.mark.parametrize("bad", ["../secret.jpg", "/etc/passwd", "sub/room.jpg", ".hidden", "", None, "nope.jpg"])
def test_unsafe_or_missing_photo_is_rejected(uploads, bad):
    r = gen(uploads, make_post(raises=AssertionError("must not call")), photo=bad)
    assert not r["ok"] and r["fallback_reason"] == "photo not found"
