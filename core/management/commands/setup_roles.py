from django.core.management.base import BaseCommand

from core.roles import ROLES, setup_roles


class Command(BaseCommand):
    help = "Create or update the 9 Eshraka roles and their permissions."

    def handle(self, *args, **options):
        created = setup_roles()
        self.stdout.write(self.style.SUCCESS(f"Roles ready: {len(ROLES)} ({len(created)} new)"))
