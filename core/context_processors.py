from django.conf import settings


def environment(request):
    """Lets every page show a TEST banner so nobody confuses Test with Live."""
    return {"ESHRAKA_ENV": settings.ESHRAKA_ENV, "IS_TEST_SYSTEM": settings.ESHRAKA_ENV == "test"}


def launchpad(request):
    """Spaces and tiles for the bar at the top of every page, built only if the page shows it."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or not user.is_staff:
        return {}
    from .launchpad import lazy

    return {"launchpad": lazy(request)}


def home(request):
    """Cards and exceptions for the home screen only (other pages stay fast)."""
    match = getattr(request, "resolver_match", None)
    user = getattr(request, "user", None)
    if match is None or match.view_name != "admin:index" or user is None or not user.is_authenticated:
        return {}
    from .home import for_user

    cards, alerts = for_user(user)
    return {"home_cards": cards, "home_alerts": alerts}
