from django.core.management.base import BaseCommand, CommandError

from ledger.models import Account
from posting.models import DEFAULT_MAPPING, AccountMapping


class Command(BaseCommand):
    help = "Map each business movement to its starting account (existing mappings are kept)."

    def handle(self, *args, **options):
        created = 0
        for key, code in DEFAULT_MAPPING.items():
            try:
                account = Account.objects.get(code=code)
            except Account.DoesNotExist as exc:
                raise CommandError(f"Account {code} not found. Run seed_chart first.") from exc
            _obj, was_created = AccountMapping.objects.get_or_create(key=key, defaults={"account": account})
            created += was_created
        self.stdout.write(self.style.SUCCESS(f"Account mappings ready ({created} new)."))
