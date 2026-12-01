from django.core.management.base import BaseCommand

from ledger.chart import load_chart


class Command(BaseCommand):
    help = "Load Eshraka's starting chart of accounts (existing codes are left as they are)."

    def handle(self, *args, **options):
        created = load_chart()
        self.stdout.write(self.style.SUCCESS(f"Chart of accounts ready ({created} new accounts)."))
