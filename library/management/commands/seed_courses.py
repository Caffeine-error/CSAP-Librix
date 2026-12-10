from django.core.management.base import BaseCommand
from accounts.models import Course

class Command(BaseCommand):
    help = "Add the CSAP course list without removing existing course records."
    def handle(self, *args, **options):
        names = ["Bachelor of Science in Accounting Technology", "Bachelor of Science in Criminology", "Bachelor of Science in Education", "Bachelor of Science in Information Systems", "Bachelor of Science in Nursing", "Bachelor of Science in Engineering", "Bachelor of Science in Office Administration", "Bachelor of Science in Psychology", "Bachelor of Science in Tourism Management"]
        for name in names: Course.objects.get_or_create(name=name)
        self.stdout.write(self.style.SUCCESS("CSAP courses are ready."))
