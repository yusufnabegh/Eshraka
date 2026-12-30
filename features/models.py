from django.db import models
from django.utils.translation import gettext_lazy as _


class ModuleSwitch(models.Model):
    """One row per optional module. Rows are created by the code
    (setup_eshraka); people only switch them on or off."""

    code = models.SlugField(_("code"), max_length=50, unique=True)
    name_ar = models.CharField(_("name (Arabic)"), max_length=200)
    name_en = models.CharField(_("name (English)"), max_length=200)
    enabled = models.BooleanField(_("switched on"), default=False)
    changed_at = models.DateTimeField(_("changed at"), auto_now=True)

    class Meta:
        ordering = ["code"]
        verbose_name = _("module switch")
        verbose_name_plural = _("module switches")

    def __str__(self):
        return f"{self.code}: {self.name_ar}"
