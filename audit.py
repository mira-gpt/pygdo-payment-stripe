import os
from datetime import datetime, timezone
from pathlib import Path

from gdo.base.Application import Application


def audit(event, order_id=None):
    """Log only code-owned outcomes and local numeric order IDs."""
    now = datetime.now(timezone.utc)
    if not event.isascii() or not event.replace('_', '').isalnum():
        return
    try:
        directory = Path(Application.file_path('protected/logs'))
        path = directory / f'{now:%Y%m%d}_stripe.log'
        suffix = f' order={int(order_id)}' if order_id is not None else ''
        fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, f'{now.isoformat(timespec="seconds")} {event}{suffix}\n'.encode('ascii'))
        finally:
            os.close(fd)
    except (OSError, ValueError, TypeError, AttributeError):
        # A logging problem must not alter payment decisions or webhook retries.
        return
