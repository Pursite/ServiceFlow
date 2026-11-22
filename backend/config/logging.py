from logging import Formatter


class MetadataFormatter(Formatter):
    """Keep third-party diagnostics free of request data and exception payloads."""

    def format(self, record):
        return f"{record.levelname} {record.name}"
