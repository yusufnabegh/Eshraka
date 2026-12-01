"""Audit log: every module registers the records it wants tracked."""

from django.db.models.signals import post_delete, post_save

from .middleware import get_current_user

_registered = set()


def _summary(instance):
    try:
        return str(instance)[:500]
    except Exception:  # never let logging break a save
        return ""


def _on_save(sender, instance, created, raw=False, **kwargs):
    if raw:  # fixture loading
        return
    from .models import AuditLog

    AuditLog.objects.create(
        user=get_current_user(),
        action=AuditLog.Action.CREATE if created else AuditLog.Action.UPDATE,
        model=sender._meta.label,
        object_id=str(instance.pk),
        summary=_summary(instance),
    )


def _on_delete(sender, instance, **kwargs):
    from .models import AuditLog

    AuditLog.objects.create(
        user=get_current_user(),
        action=AuditLog.Action.DELETE,
        model=sender._meta.label,
        object_id=str(instance.pk),
        summary=_summary(instance),
    )


def track(*models):
    for model in models:
        if model in _registered:
            continue
        post_save.connect(_on_save, sender=model, dispatch_uid=f"audit-save-{model._meta.label}")
        post_delete.connect(_on_delete, sender=model, dispatch_uid=f"audit-delete-{model._meta.label}")
        _registered.add(model)
