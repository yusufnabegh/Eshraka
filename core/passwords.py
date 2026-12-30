"""Temporary passwords: a password set by someone else must be replaced by the
user at their next login.

- An administrator creates a user or sets a user's password  -> must change.
- The user changes their own password                         -> done.
- Passwords set from the command line (createsuperuser, shell) are not
  marked, because there is no logged-in administrator behind them."""

from django.contrib.auth import get_user_model
from django.db.models.signals import post_save, pre_save

from .middleware import get_current_user


def _remember_password_change(sender, instance, **kwargs):
    if instance.pk is None:
        instance._eshraka_password_changed = True
        return
    old = sender.objects.filter(pk=instance.pk).values_list("password", flat=True).first()
    instance._eshraka_password_changed = old != instance.password


def _update_password_status(sender, instance, created, **kwargs):
    if not getattr(instance, "_eshraka_password_changed", False):
        return
    instance._eshraka_password_changed = False
    actor = get_current_user()
    if actor is None:
        return
    from .models import PasswordStatus

    by_someone_else = actor.pk != instance.pk
    PasswordStatus.objects.update_or_create(
        user=instance,
        defaults={"must_change": by_someone_else, "set_by": actor if by_someone_else else None},
    )


def connect():
    User = get_user_model()
    pre_save.connect(_remember_password_change, sender=User, dispatch_uid="eshraka_pw_pre")
    post_save.connect(_update_password_status, sender=User, dispatch_uid="eshraka_pw_post")
