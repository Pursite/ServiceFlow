from django.db import transaction

from .authentication import lock_actor
from .errors import AccountError
from .owner_identity import invalidate_changed_names


def update_profile(request, **names):
    if not names or names.keys() - {"first_name", "last_name"}:
        raise AccountError("validation_error")
    with transaction.atomic():
        user = lock_actor(request.user)
        changed = any(getattr(user, field) != value for field, value in names.items())
        for field, value in names.items():
            setattr(user, field, value)
        user.save(update_fields=names.keys())
        if changed:
            invalidate_changed_names(user)
    return user
