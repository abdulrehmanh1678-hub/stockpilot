from django.core.management.base import BaseCommand, CommandError

from inventory.services import find_mismatches


class Command(BaseCommand):
    help = "Check every stock figure against the full movement history."

    def handle(self, *args, **options):
        problems = find_mismatches()
        for product, _ledger, reason in problems:
            self.stderr.write(f"{product.sku} {product.name}: {reason}")
        if problems:
            raise CommandError(f"{len(problems)} product(s) don't match their history.")
        self.stdout.write(self.style.SUCCESS("Every stock figure matches its history."))
