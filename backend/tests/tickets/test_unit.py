from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.accounts.security import request_budgets
from apps.accounts.security.repository import RateLimited, SecurityUnavailable
from apps.common import images
from apps.tickets import api
from apps.tickets.models import Category
from apps.tickets.policy import MAX_BODY_BYTES, description
from apps.tickets.storage import TicketStorage, private_root
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpRequest
from PIL import Image, PngImagePlugin

TEXT = "A description for the support team."


def image_bytes(fmt="PNG"):
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("private-note", "synthetic metadata")
    raw = BytesIO()
    Image.new("RGB", (20, 10), (200, 30, 80)).save(raw, fmt, pnginfo=metadata)
    return raw.getvalue()


def upload(fmt="PNG"):
    return SimpleUploadedFile("test." + fmt.lower(), image_bytes(fmt), "image/" + fmt.lower())


@pytest.mark.parametrize("category", Category.values)
def test_all_categories_accept_plain_persian(category):
    text = "  می‌خواهم گزارشی ثبت کنم.\r\nخط دوم.  "
    serializer = api.serializers.Submission(data={"category": category, "description": text})
    assert serializer.is_valid(), serializer.errors
    assert serializer.validated_data["description"] == "می‌خواهم گزارشی ثبت کنم.\nخط دوم."


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("", "min_length"),
        (" \t\n", "min_length"),
        ("a" * 9, "min_length"),
        ("\u200c" * 20, "min_length"),
        ("a" * 3001, "max_length"),
        (TEXT + "\0", "invalid"),
    ],
)
def test_description_bounds(text, code):
    with pytest.raises(ValueError, match=code):
        description(text)
    assert description("a" * 10) == "a" * 10
    assert len(description("😃" * 3000)) == 3000


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_images_reencode_to_private_webp(fmt):
    data, dimensions = images.sanitize_image(
        image_bytes(fmt), f"test.{fmt.lower()}", f"image/{fmt.lower()}", verify=True
    )
    with Image.open(BytesIO(data)) as decoded:
        assert decoded.format == "WEBP"
        assert dimensions == (20, 10)
        assert not ({"private-note", "exif", "icc_profile"} & decoded.info.keys())


@pytest.mark.parametrize(
    ("name", "mime", "data"),
    [
        ("test.svg", "image/svg+xml", b"<svg/>"),
        ("test.png", "image/jpeg", image_bytes()),
        ("test.jpg", "image/png", image_bytes()),
        ("test.png", "image/png", image_bytes()[:50]),
    ],
)
def test_invalid_image_content(name, mime, data):
    with pytest.raises(images.InvalidImage):
        images.sanitize_image(data, name, mime, verify=True)


def test_image_input_limits_check_actual_bytes_and_decoded_pixels(monkeypatch):
    file = upload()
    file.size = 1
    monkeypatch.setattr(images, "MAX_IMAGE_BYTES", 8)
    with pytest.raises(images.ImageTooLarge):
        images.read_image(file)
    monkeypatch.setattr(images, "MAX_PIXELS", 199)
    with pytest.raises(images.InvalidImage):
        images.sanitize_image(image_bytes(), "test.png", "image/png", verify=True)


def test_decompression_bomb_and_encoded_size(monkeypatch):
    data = image_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
        with pytest.raises(images.InvalidImage):
            images.sanitize_image(data, "test.png", "image/png", verify=True)
    monkeypatch.setattr(images, "MAX_IMAGE_BYTES", 8)
    with pytest.raises(images.InvalidImage):
        images.sanitize_image(data, "test.png", "image/png", verify=True)


def test_animated_webp_is_rejected():
    raw = BytesIO()
    Image.new("RGB", (25, 25), "red").save(
        raw, "WEBP", save_all=True, append_images=[Image.new("RGB", (25, 25), "blue")]
    )
    with pytest.raises(images.InvalidImage):
        images.sanitize_image(raw.getvalue(), "test.webp", "image/webp", verify=True)


@pytest.mark.parametrize("declared", ["", "12", str(MAX_BODY_BYTES)])
def test_stream_bound_handles_missing_and_misleading_length(declared):
    request = HttpRequest()
    request.META["CONTENT_LENGTH"] = declared
    request._stream = BytesIO(b"X" * (MAX_BODY_BYTES + 2))
    assert api.bound_multipart(request) == ("request_too_large", 413)
    assert request._stream.tell() == MAX_BODY_BYTES + 1


def test_bounded_unframed_body_and_length_mismatch():
    request = HttpRequest()
    request._stream = BytesIO(b"bounded")
    assert api.bound_multipart(request) is None
    assert request.body == b"bounded" and request.META["CONTENT_LENGTH"] == "7"
    request = HttpRequest()
    request.META["CONTENT_LENGTH"] = "15"
    request._stream = BytesIO(b"bounded")
    assert api.bound_multipart(request) == ("ticket_invalid_multipart", 400)


def test_storage_exact_key_permissions_and_symlinks(ticket_media, tmp_path, settings):
    storage = TicketStorage(str(ticket_media))
    key = uuid4().hex + ".webp"
    storage.write(key, b"example")
    assert (ticket_media / key).stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        storage.write(key, b"unrelated")
    with storage.open(key, "rb") as file:
        assert file.read() == b"example"
    with pytest.raises(OSError):
        storage.write("../outside.webp", b"no")
    outside = tmp_path / "outside.webp"
    outside.write_bytes(b"untouched")
    linked_key = uuid4().hex + ".webp"
    (ticket_media / linked_key).symlink_to(outside)
    with pytest.raises(OSError):
        storage.open(linked_key, "rb")
    storage.delete(linked_key)
    assert outside.read_bytes() == b"untouched"
    alias = tmp_path / "alias"
    alias.symlink_to(ticket_media, target_is_directory=True)
    with pytest.raises(OSError):
        private_root(str(alias))
    settings.STATIC_ROOT = tmp_path / "public"
    with pytest.raises(OSError):
        private_root(str(tmp_path / "public" / "tickets"))
    with pytest.raises(OSError):
        private_root(str(tmp_path))


@pytest.mark.redis
def test_ticket_and_existing_rate_windows(isolated_redis, monkeypatch, settings):
    settings.ACCOUNTS_REDIS_SECURITY_ENABLED = True
    settings.RATE_LIMIT_HMAC_KEY = b"T" * 32
    with isolated_redis("security") as repository:
        monkeypatch.setattr(request_budgets, "redis_client", lambda *_: repository.client)
        request = SimpleNamespace(user=SimpleNamespace(pk=11), META={"REMOTE_ADDR": "127.0.0.1"})
        api.budget(request, "submit")
        request_budgets.consume(
            request, namespace="scheduling", operation="availability", limits=(1, 2, 3)
        )
        with pytest.raises(RateLimited) as error:
            request_budgets.consume(
                request, namespace="scheduling", operation="availability", limits=(1, 2, 3)
            )
        assert 1 <= error.value.retry_after <= 60
        for _ in range(4):
            api.budget(request, "submit")
        with pytest.raises(RateLimited) as error:
            api.budget(request, "submit")
        assert 840 < error.value.retry_after <= 900
    monkeypatch.setattr(request_budgets, "redis_client", lambda *_: None)
    with pytest.raises(SecurityUnavailable):
        api.budget(request, "submit")
