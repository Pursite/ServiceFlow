from unicodedata import normalize


def localized_name(entry, lang) -> str:
    return (entry.name_fa or entry.name) if lang == "fa" else entry.name


def normalized_text(value, *, multiline=False):
    if multiline:
        value = value.replace("\r\n", "\n").replace("\r", "\n")
    return normalize("NFC", value.strip())
