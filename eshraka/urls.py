from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from core import launchpad, reports

urlpatterns = [
    path("i18n/", include("django.conf.urls.i18n")),  # language switch (Arabic / English)
    *reports.urls,
    *launchpad.urls(),
    path("admin/", admin.site.urls),
    path("", RedirectView.as_view(url="/admin/", permanent=False)),
]
