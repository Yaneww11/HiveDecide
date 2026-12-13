"""Create demo users and two draft tasks on thesis Table 2.1, for trying the frontend."""

from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from hive_decide.apps.decisions.services import demo


class Command(BaseCommand):
    help = "Create demo users and a GCBIM and a BIMBee1 draft task on thesis Table 2.1."

    def handle(self, *args: Any, **options: Any) -> None:
        # The demo password is public, so these accounts must never reach a real deployment.
        if not settings.DEBUG:
            raise CommandError("seed_demo runs only with DEBUG=True.")
        created = demo.seed_demo()
        if created:
            self.stdout.write("Created: " + ", ".join(created) + ".")
        else:
            self.stdout.write("Nothing to create: the demo data already exists.")
        self.stdout.write("Demo users:")
        for user in demo.DEMO_USERS:
            self.stdout.write(f"  {user.display_name}: {user.email}")
        self.stdout.write(f"Password: {demo.PASSWORD}")
