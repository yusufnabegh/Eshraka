from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "First-time setup of a Test or Live system: roles, settings, lists, chart of accounts, mappings."

    def handle(self, *args, **options):
        for name in ("setup_modules", "setup_roles", "seed_basics", "seed_chart", "seed_mappings"):
            call_command(name, stdout=self.stdout)
