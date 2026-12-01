from django.conf import settings


def environment(request):
    """Lets every page show a TEST banner so nobody confuses Test with Live."""
    return {"ESHRAKA_ENV": settings.ESHRAKA_ENV, "IS_TEST_SYSTEM": settings.ESHRAKA_ENV == "test"}
