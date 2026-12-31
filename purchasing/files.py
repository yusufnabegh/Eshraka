"""Photos and PDFs of supplier invoices: checked by content, not by name."""

from django.utils.translation import gettext as _

from .models import InvoiceFile

FilesField = "photos"
MAX_BYTES = 8 * 1024 * 1024
MAX_FILES = 10


def kind_of(head):
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def add_files(invoice, uploads, user):
    """Saves the good files and returns a message for each one refused."""
    problems = []
    for upload in uploads:
        if invoice.files.count() >= MAX_FILES:
            problems.append(_("An invoice can have up to %(n)d files.") % {"n": MAX_FILES})
            break
        kind = kind_of(upload.read(16))
        if kind is None:
            problems.append(_("%(name)s is not a photo (JPG, PNG, WEBP) or PDF.") % {"name": upload.name[:80]})
        elif upload.size > MAX_BYTES:
            problems.append(_("%(name)s is larger than 8 MB.") % {"name": upload.name[:80]})
        else:
            upload.seek(0)
            InvoiceFile.objects.create(invoice=invoice, name=upload.name[:200], content_type=kind, content=upload.read(),
                                       added_by=user)
    return problems
