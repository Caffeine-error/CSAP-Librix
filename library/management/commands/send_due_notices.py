from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone
from library.models import AuditLog, Loan, Notice

class Command(BaseCommand):
    help = "Create idempotent notices for loans due soon or already overdue."
    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=2, help="How many days ahead to remind students")
    def handle(self, *args, **options):
        today = timezone.localdate()
        due_soon = Loan.objects.filter(status="borrowed", due_at__gte=today, due_at__lte=today + timedelta(days=max(0, options["days"]))).select_related("student", "book")
        overdue = Loan.objects.filter(status="borrowed", due_at__lt=today).select_related("student", "book")
        created = 0
        for loan in due_soon:
            message = f"Reminder: {loan.book.title} is due on {loan.due_at:%b %d}. Please return it to the library."
            _, was_created = Notice.objects.get_or_create(recipient=loan.student, message=message)
            created += int(was_created)
        for loan in overdue:
            message = f"{loan.book.title} was due on {loan.due_at:%b %d}. Please return it or contact the library."
            _, was_created = Notice.objects.get_or_create(recipient=loan.student, message=message)
            created += int(was_created)
        if created: AuditLog.objects.create(action="due_notices_created", object_type="Notice", detail={"count":created})
        self.stdout.write(self.style.SUCCESS(f"Created {created} due/overdue notice(s)."))
