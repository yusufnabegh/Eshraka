"""Remember the logged-in user for the duration of a request, so the audit
log can record who made each change."""

import contextvars

_current_user = contextvars.ContextVar("eshraka_current_user", default=None)


def get_current_user():
    return _current_user.get()


class CurrentUserMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        token = _current_user.set(user if user is not None and user.is_authenticated else None)
        try:
            return self.get_response(request)
        finally:
            _current_user.reset(token)


class ForcePasswordChangeMiddleware:
    """Sends a user who is still on a temporary password to the change-password
    page until they choose their own."""

    ALLOWED_NAMES = ("admin:password_change", "admin:password_change_done", "admin:logout", "admin:jsi18n")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and not self._allowed(request.path):
            from .models import PasswordStatus

            if PasswordStatus.must_change_for(user):
                from django.contrib import messages
                from django.shortcuts import redirect
                from django.utils.translation import gettext as _

                messages.warning(request, _("Your password is temporary. Please choose your own new password to continue."))
                return redirect("admin:password_change")
        return self.get_response(request)

    def _allowed(self, path):
        from django.conf import settings
        from django.urls import reverse

        if path.startswith(("/i18n/", "/" + settings.STATIC_URL.lstrip("/"))):
            return True
        return any(path == reverse(name) for name in self.ALLOWED_NAMES)
