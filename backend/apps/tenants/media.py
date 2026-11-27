import hashlib
import logging
import warnings
from datetime import timedelta
from io import BytesIO

from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.db import transaction
from django.http import FileResponse
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError

from .models import BusinessImage, MediaState, TenantCommandReceipt, TenantMediaObject
from .services import authorized, check_revision, fail, finish_receipt, receipt, save_workspace

MAX_IMAGE_BYTES = 5 * 1024**2
MAX_MULTIPART_BYTES = 6 * 1024**2
MAX_EDGE = 4096
MAX_PIXELS = 16_000_000
ENCODED_EDGE = 2048
FORMATS = ("JPEG", "PNG", "WEBP")
MIME_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
LOG = logging.getLogger("serviceflow.tenants.media")


def storage():
    return storages["tenant_media"]


def process_image(upload):
    if upload.size > MAX_IMAGE_BYTES:
        fail("request_too_large", 413)
    original = upload.read(MAX_IMAGE_BYTES + 1)
    if len(original) > MAX_IMAGE_BYTES:
        fail("request_too_large", 413)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(original), formats=FORMATS) as source:
                size = source.width, source.height
                if (
                    max(size) > MAX_EDGE
                    or size[0] * size[1] > MAX_PIXELS
                    or getattr(source, "n_frames", 1) != 1
                    or upload.content_type
                    not in (MIME_TYPES[source.format], "application/octet-stream")
                ):
                    fail("invalid_image", 400)
                extension = upload.name.rsplit(".", 1)[-1].lower()
                if extension not in (
                    ("jpg", "jpeg") if source.format == "JPEG" else (source.format.lower(),)
                ):
                    fail("invalid_image", 400)
                source.load()
                oriented = ImageOps.exif_transpose(source)
                mode = (
                    "RGBA"
                    if "A" in oriented.getbands() or "transparency" in oriented.info
                    else "RGB"
                )
                image = oriented.convert(mode)
                image.info.clear()
                image.thumbnail((ENCODED_EDGE, ENCODED_EDGE))
                encoded = BytesIO()
                image.save(encoded, format="WEBP", quality=82, method=4)
                if encoded.tell() > MAX_IMAGE_BYTES:
                    fail("invalid_image", 400)
                return encoded.getvalue(), image.size, hashlib.sha256(original).hexdigest()
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        fail("invalid_image", 400)


def image_for(tenant, identifier):
    image = (
        BusinessImage.objects.filter(
            tenant=tenant,
            media_object__tenant=tenant,
            media_object__state=MediaState.ATTACHED,
            pk=identifier,
        )
        .select_related("media_object")
        .first()
    )
    if image is None:
        fail("not_found", 404)
    return image


def set_pending(media):
    media.state = MediaState.DELETE_PENDING
    media.next_cleanup_at = timezone.now()
    media.save(update_fields=["state", "next_cleanup_at", "updated_at"])


def make_reclaimable(receipt_id):
    TenantCommandReceipt.objects.filter(pk=receipt_id, state="IN_PROGRESS").delete()


def publish_image(request, tenant_id, revision, key, upload, *, replace_id=None):
    data, (width, height), fingerprint = process_image(upload)
    scope = "image_replace" if replace_id else "image_upload"
    with authorized(request, tenant_id, allow_suspended=True) as (tenant, _, actor):
        row, replay = receipt(
            actor, scope, key, [tenant_id, replace_id, fingerprint], tenant=tenant
        )
        if replay:
            if not tenant.images.filter(pk=row.result_ids[0]).exists():
                fail("idempotency_result_unavailable")
            return image_for(tenant, row.result_ids[0]), True, tenant.revision
        check_revision(tenant, revision)
        if not replace_id and tenant.images.count() >= 6:
            fail("image_limit_reached")
        if replace_id:
            image_for(tenant, replace_id)
        now = timezone.now()
        if (
            TenantMediaObject.objects.filter(
                tenant=tenant, created_at__gte=now - timedelta(hours=1)
            ).count()
            >= 30
        ):
            fail("image_rate_limited", 429, retry_after=3600)
        media = TenantMediaObject(tenant=tenant, next_cleanup_at=now + timedelta(hours=1))
        media.storage_key = f"tenants/{tenant.pk}/{media.pk}.webp"
        media.save()
        row.result_ids = [str(media.pk)]
        row.expires_at = now + timedelta(hours=1)
        row.save(update_fields=["result_ids", "expires_at"])

    try:
        with transaction.atomic():
            media = TenantMediaObject.objects.select_for_update().get(pk=media.pk)
            if media.state != MediaState.RESERVED or media.next_cleanup_at <= timezone.now():
                fail("operation_expired")
            actual = storage().save(media.storage_key, ContentFile(data))
            if actual != media.storage_key:
                # The configured private backend must keep the reserved key stable.
                storage().delete(actual)
                fail("media_unavailable", 503)
            media.state, media.byte_size, media.width, media.height = (
                MediaState.STORED,
                len(data),
                width,
                height,
            )
            media.save(update_fields=["state", "byte_size", "width", "height", "updated_at"])
    except OSError:
        make_reclaimable(row.pk)
        fail("media_unavailable", 503)

    try:
        with authorized(request, tenant_id, allow_suspended=True) as (tenant, _, actor):
            check_revision(tenant, revision)
            media = (
                TenantMediaObject.objects.select_for_update()
                .filter(
                    pk=media.pk,
                    tenant=tenant,
                    state=MediaState.STORED,
                    next_cleanup_at__gt=timezone.now(),
                )
                .first()
            )
            if not media:
                fail("operation_expired")
            row = (
                TenantCommandReceipt.objects.select_for_update()
                .filter(
                    pk=row.pk,
                    state="IN_PROGRESS",
                    expires_at__gt=timezone.now(),
                )
                .first()
            )
            if not row:
                fail("operation_expired")
            if replace_id:
                image = image_for(tenant, replace_id)
                old = TenantMediaObject.objects.select_for_update().get(pk=image.media_object_id)
                image.media_object = media
                image.save(update_fields=["media_object", "updated_at"])
                set_pending(old)
            else:
                position = tenant.images.count()
                if position >= 6:
                    fail("image_limit_reached")
                image = BusinessImage.objects.create(
                    tenant=tenant, media_object=media, position=position, is_cover=position == 0
                )
            media.state, media.next_cleanup_at = MediaState.ATTACHED, None
            media.save(update_fields=["state", "next_cleanup_at", "updated_at"])
            row.expires_at = timezone.now() + timedelta(days=30)
            row.save(update_fields=["expires_at"])
            finish_receipt(row, image.pk)
            save_workspace(
                tenant,
                actor,
                "image_replaced" if replace_id else "image_added",
                public=True,
                target=image.pk,
            )
            return image, False, tenant.revision
    except Exception:
        # The reserved object remains in durable cleanup even when finalization fails.
        if row:
            make_reclaimable(row.pk)
        raise


def change_gallery(tenant, actor, command, data):
    images = list(tenant.images.select_for_update().order_by("position"))
    if command == "order":
        by_id = {image.pk: image for image in images}
        if set(data) != by_id.keys() or len(data) != len(images):
            fail("invalid_image_order", 400)
        if [image.pk for image in images] == data:
            return
        for position, identifier in enumerate(data):
            by_id[identifier].position = position
        BusinessImage.objects.bulk_update(images, ["position"])
    elif command == "cover":
        if data is not None:
            image_for(tenant, data)
        if next((image.pk for image in images if image.is_cover), None) == data:
            return
        tenant.images.filter(is_cover=True).update(is_cover=False)
        if data:
            tenant.images.filter(pk=data).update(is_cover=True)
    else:
        image = image_for(tenant, data)
        selected = image.is_cover
        old = TenantMediaObject.objects.select_for_update().get(pk=image.media_object_id)
        image.delete()
        set_pending(old)
        remaining = [entry for entry in images if entry.pk != data]
        for position, entry in enumerate(remaining):
            entry.position = position
            if selected:
                entry.is_cover = position == 0
        BusinessImage.objects.bulk_update(remaining, ["position", "is_cover"])
    save_workspace(
        tenant,
        actor,
        "gallery_" + command,
        public=True,
        target=data if command == "delete" else None,
    )


@transaction.atomic
def clean_media(identifier):
    now = timezone.now()
    media = (
        TenantMediaObject.objects.select_for_update(skip_locked=True)
        .filter(
            pk=identifier,
            next_cleanup_at__lte=now,
        )
        .exclude(state=MediaState.ATTACHED)
        .first()
    )
    if media is None or BusinessImage.objects.filter(media_object=media).exists():
        return
    try:
        storage().delete(media.storage_key)
    except OSError:
        media.cleanup_attempts += 1
        media.next_cleanup_at = now + timedelta(
            minutes=min(60, 2 ** min(media.cleanup_attempts, 6))
        )
        media.save(update_fields=["cleanup_attempts", "next_cleanup_at", "updated_at"])
        LOG.warning("Tenant image cleanup will retry.")
        return
    media.delete()


def image_response(image):
    try:
        file = storage().open(image.media_object.storage_key, "rb")
    except FileNotFoundError:
        fail("media_unavailable", 503)
    response = FileResponse(file, content_type="image/webp")
    response["X-Content-Type-Options"] = "nosniff"
    return response
