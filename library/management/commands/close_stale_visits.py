from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone
from library.services import close_stale_visits
from library.models import AuditLog

class Command(BaseCommand):
    help = "Close visits left open on earlier dates, using the configured closing time where available."
    def handle(self, *args, **options):
        count = close_stale_visits(timezone.localdate() - timedelta(days=1))
        if count:
            AuditLog.objects.create(action="stale_visits_closed", object_type="Attendance", detail={"count":count})
        self.stdout.write(self.style.SUCCESS(f"Closed {count} stale visit(s)."))
