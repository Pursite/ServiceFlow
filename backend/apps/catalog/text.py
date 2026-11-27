from unicodedata import normalize


def normalized_text(value, *, multiline=False):
    if multiline:
        value = value.replace("\r\n", "\n").replace("\r", "\n")
    return normalize("NFC", value.strip())
