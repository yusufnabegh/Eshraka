from django.core.management.base import BaseCommand

from features.registry import ensure_switches


class Command(BaseCommand):
    help = "Create a switch for each newly installed module (on in Test, off in Live)."

    def handle(self, *args, **options):
        created = ensure_switches()
        self.stdout.write(f"module switches added: {', '.join(created) or 'none'}")
