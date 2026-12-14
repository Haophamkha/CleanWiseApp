import time
from django.db import close_old_connections
from django.core.management.base import BaseCommand
from apps.complaints.sla import check_all


class Command(BaseCommand):
    help = 'Check complaint deadlines once, or every 60 seconds with --watch (local development).'

    def add_arguments(self, parser):
        parser.add_argument('--watch', action='store_true')

    def handle(self, *args, **options):
        while True:
            close_old_connections()
            try:
                self.stdout.write(f'Complaint SLA: {check_all()} new alerts')
            except Exception as exc:
                if not options['watch']:
                    raise
                self.stderr.write(f'Complaint SLA check failed; retry in 60 seconds: {type(exc).__name__}')
            if not options['watch']:
                break
            time.sleep(60)
