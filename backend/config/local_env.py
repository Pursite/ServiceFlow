import logging
from io import StringIO

import environ


def read_local_env(path):
    """Read local settings without injecting them into the process or logging file contents."""
    try:
        contents = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}

    class LocalEnv(environ.Env):
        ENVIRON = {}

    # django-environ logs the full text of lines that fail parsing. Keep those
    # diagnostics out of the application's startup and provisioning logs.
    class SuppressDotenvDiagnostics(logging.Filter):
        def filter(self, record):
            return False

    logger = logging.getLogger("environ.environ")
    redact = SuppressDotenvDiagnostics()
    logger.addFilter(redact)
    try:
        LocalEnv.read_env(StringIO(contents))
    finally:
        logger.removeFilter(redact)
    return LocalEnv.ENVIRON
