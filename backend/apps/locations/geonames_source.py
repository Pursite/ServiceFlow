"""Validated, bounded readers for the official GeoNames snapshot files."""

import hashlib
import json
import re
import struct
from contextlib import contextmanager
from datetime import date
from functools import lru_cache
from pathlib import Path
from unicodedata import category, normalize
from uuid import NAMESPACE_URL, uuid5
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from django.core.exceptions import ValidationError

from .models import validate_timezone

BASE_URL = "https://download.geonames.org/export/dump/"
DATA_DIR = Path(__file__).resolve().parent / "data"
REQUIRED_FILES = {"countryInfo.txt", "admin1CodesASCII.txt", "allCountries.zip"}
NAME_ARCHIVE = "alternateNamesV2.zip"
MEMBERS = {
    "allCountries.zip": {"allCountries.txt"},
    NAME_ARCHIVE: {"alternateNamesV2.txt", "iso-languagecodes.txt"},
}
MAX_LINE = 1024 * 1024
GIB = 1024**3
PLACE_CODES = {
    "PPL",
    "PPLA",
    "PPLA2",
    "PPLA3",
    "PPLA4",
    "PPLA5",
    "PPLC",
    "PPLCD",
    "PPLF",
    "PPLG",
    "PPLL",
    "PPLR",
    "STLMT",
}
DEMO_CROSSWALK = (
    ("BE", "16", 2950157, 2950159, "Q64"),
    ("HH", "04", 2911297, 2911298, "Q1055"),
    ("BY", "02", 2951839, 2867714, "Q1726"),
)
DEMO_CITY_IDS = {
    city_id: uuid5(NAMESPACE_URL, f"https://www.wikidata.org/entity/{wikidata}")
    for _, _, _, city_id, wikidata in DEMO_CROSSWALK
}


class SourceError(ValueError):
    pass


def positive_id(value):
    if not re.fullmatch(r"[1-9][0-9]{0,18}", value) or int(value) > 2**63 - 1:
        raise SourceError("Invalid GeoNames identifier.")
    return int(value)


def name_text(value, maximum):
    value = normalize("NFC", value.strip())
    if not value or len(value) > maximum or any(category(char) == "Cc" for char in value):
        raise SourceError("Invalid GeoNames name.")
    return value


def admin_token(value):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,20}", value):
        raise SourceError("Invalid GeoNames admin1 token.")
    return value


@lru_cache(maxsize=1024)
def source_timezone(value):
    if value and len(value) <= 64:
        try:
            validate_timezone(value)
        except ValidationError:
            pass
        else:
            return value
    return None


def read_manifest(path):
    with path.open("rb") as stream:
        raw = stream.read(128 * 1024 + 1)
    if len(raw) > 128 * 1024:
        raise SourceError("Snapshot manifest exceeds its size limit.")
    try:
        manifest = json.loads(raw)
        snapshot_date = date.fromisoformat(manifest["snapshot_date"])
        entries = manifest["files"]
        if manifest["snapshot_date"] != snapshot_date.isoformat() or snapshot_date > date.today():
            raise ValueError
        if not REQUIRED_FILES <= entries.keys() <= REQUIRED_FILES | {NAME_ARCHIVE}:
            raise ValueError
        for name, entry in entries.items():
            limit = GIB if name in MEMBERS else 16 * 1024**2
            if (
                entry["url"] != BASE_URL + name
                or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
                or type(entry["bytes"]) is not int
                or not 0 < entry["bytes"] <= limit
            ):
                raise ValueError
    except AttributeError, KeyError, TypeError, ValueError:
        raise SourceError("Invalid snapshot manifest.") from None
    return snapshot_date, entries


@contextmanager
def verified_file(directory, name, entry):
    path = directory / name
    if path.is_symlink() or not path.is_file():
        raise SourceError(f"Expected a regular file for {name}.")
    with path.open("rb") as source:
        if source.seek(0, 2) != entry["bytes"]:
            raise SourceError(f"File size mismatch for {name}.")
        source.seek(0)
        if hashlib.file_digest(source, "sha256").hexdigest() != entry["sha256"]:
            raise SourceError(f"SHA-256 mismatch for {name}.")
        source.seek(0)
        yield source
        source.seek(0)
        if hashlib.file_digest(source, "sha256").hexdigest() != entry["sha256"]:
            raise SourceError(f"File changed during validation: {name}.")


def check_zip_directory(source, total_bytes):
    tail_size = min(total_bytes, 65557)
    source.seek(-tail_size, 2)
    tail = source.read(tail_size)
    start = tail.rfind(b"PK\x05\x06")
    if start < 0 or len(tail) - start < 22:
        raise SourceError("ZIP central directory is missing.")
    _, disk, central_disk, per_disk, entries, size, offset, comment = struct.unpack_from(
        "<4s4H2IH", tail, start
    )
    if (
        disk
        or central_disk
        or not 1 <= entries == per_disk <= 2
        or size > 65536
        or offset + size != total_bytes - tail_size + start
        or len(tail) - start != 22 + comment
    ):
        raise SourceError("ZIP central directory exceeds its supported layout or size.")
    source.seek(0)


@contextmanager
def source_stream(directory, name, entry):
    with verified_file(directory, name, entry) as source:
        if name not in MEMBERS:
            yield source
            return
        check_zip_directory(source, entry["bytes"])
        with ZipFile(source) as archive:
            entries = archive.infolist()
            member = name.removesuffix(".zip") + ".txt"
            if (
                len(entries) != len({item.filename for item in entries})
                or member not in archive.namelist()
                or not set(archive.namelist()) <= MEMBERS[name]
                or any(
                    item.flag_bits & 1
                    or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or item.file_size > (8 if name == "allCountries.zip" else 4) * GIB
                    or (item.filename == "iso-languagecodes.txt" and item.file_size > 1024**2)
                    for item in entries
                )
            ):
                raise SourceError(f"Unexpected ZIP layout for {name}.")
            for item in entries:
                if item.filename != member:
                    with archive.open(item) as auxiliary:
                        if len(auxiliary.read(1024**2 + 1)) > 1024**2:
                            raise SourceError("ZIP auxiliary member too large.")
            with archive.open(member) as lines:
                yield lines


def source_rows(directory, name, entry, columns):
    total = 0
    with source_stream(directory, name, entry) as source:
        for number, line in enumerate(iter(lambda: source.readline(MAX_LINE + 1), b""), 1):
            total += len(line)
            limit = (
                (8 if name == "allCountries.zip" else 4) * GIB
                if name in MEMBERS
                else entry["bytes"]
            )
            if len(line) > MAX_LINE or total > limit:
                raise SourceError(f"Size limit exceeded in {name} at line {number}.")
            if not line.strip() or (name == "countryInfo.txt" and line.startswith(b"#")):
                continue
            try:
                fields = line.decode("utf-8").rstrip("\r\n").split("\t")
            except UnicodeError:
                raise SourceError(f"Invalid UTF-8 in {name} at line {number}.") from None
            if len(fields) != columns:
                raise SourceError(f"Unexpected field count in {name} at line {number}.")
            yield fields
