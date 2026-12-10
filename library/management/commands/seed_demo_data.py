import secrets
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import Course, User
from library.models import (Announcement, Attendance, AuditLog, Book, BookCopy,
                            Category, Loan, Notice, Reservation)


class Command(BaseCommand):
    help = "Add a small, fictional Librix demo dataset without replacing existing records."

    def handle(self, *args, **options):
        if AuditLog.objects.filter(action="demo_data_seeded", object_id="v1").exists():
            self.stdout.write("Demo data v1 is already present; no records were changed.")
            return

        created_logins = []
        with transaction.atomic():
            course, _ = Course.objects.get_or_create(name="Prototype Studies (Sample)")
            librarian = self._user(
                "demo.librarian", "demo.librarian@example.test", "DEMO-STAFF-01",
                User.Role.LIBRARIAN, True, created_logins,
                first_name="Morgan", last_name="Sample",
            )
            reader = self._user(
                "demo.reader", "demo.reader@example.test", "DEMO-STU-0001",
                User.Role.STUDENT, True, created_logins, course=course,
                first_name="Alex", last_name="Example", year_level=2,
            )
            visitor = self._user(
                "demo.visitor", "demo.visitor@example.test", "DEMO-STU-0002",
                User.Role.STUDENT, True, created_logins, course=course,
                first_name="Jamie", last_name="Fiction",
                year_level=1,
            )
            pending = self._user(
                "demo.pending", "demo.pending@example.test", "DEMO-STU-0003",
                User.Role.STUDENT, False, created_logins, course=course,
                first_name="Taylor", last_name="Placeholder",
                year_level=1,
            )

            category_specs = [
                ("Prototype Computing", "A small synthetic category for demo records."),
                ("Prototype Literature", "A small synthetic category for demo records."),
                ("Prototype Study Skills", "A small synthetic category for demo records."),
            ]
            categories = {}
            for name, _description in category_specs:
                categories[name], _ = Category.objects.get_or_create(name=name)

            book_specs = [
                ("DEMO-LIBRIX-001", "The Library Prototype", "A. Sample", "Prototype Computing", 1),
                ("DEMO-LIBRIX-002", "Stories from Carmen Hall", "M. Example", "Prototype Literature", 2),
                ("DEMO-LIBRIX-003", "A Practical Study Guide", "R. Demo", "Prototype Study Skills", 1),
            ]
            books = {}
            copies = {}
            for isbn, title, author, category_name, copy_count in book_specs:
                book, _ = Book.objects.get_or_create(
                    isbn=isbn,
                    defaults={
                        "title": title,
                        "author": author,
                        "category": categories[category_name],
                        "description": "Fictional sample record created by seed_demo_data.",
                        "publication_year": timezone.localdate().year,
                    },
                )
                books[isbn] = book
                for copy_number in range(1, copy_count + 1):
                    barcode = f"DEMO-COPY-{isbn[-3:]}-{copy_number:02d}"
                    copy, _ = BookCopy.objects.get_or_create(
                        barcode=barcode,
                        defaults={"book": book, "status": BookCopy.Status.AVAILABLE},
                    )
                    copies[(isbn, copy_number)] = copy

            borrowed_copy = copies[("DEMO-LIBRIX-001", 1)]
            borrowed_copy.status = BookCopy.Status.BORROWED
            borrowed_copy.save(update_fields=["status"])
            now = timezone.now()
            due_date = timezone.localdate() + timedelta(days=7)
            Loan.objects.create(
                student=reader, book=books["DEMO-LIBRIX-001"], copy=borrowed_copy,
                status=Loan.Status.BORROWED, requested_at=now - timedelta(days=2),
                borrowed_at=now - timedelta(days=2), due_at=due_date,
                processed_by=librarian,
            )
            Loan.objects.create(
                student=reader, book=books["DEMO-LIBRIX-002"],
                status=Loan.Status.REQUESTED, requested_at=now - timedelta(hours=1),
            )

            held_copy = copies[("DEMO-LIBRIX-003", 1)]
            held_copy.status = BookCopy.Status.RESERVED
            held_copy.save(update_fields=["status"])
            Reservation.objects.create(
                student=reader, book=books["DEMO-LIBRIX-003"], active=True,
                ready=True, expires_at=now + timedelta(days=2),
            )

            Attendance.objects.create(
                student=reader, time_in=now - timedelta(hours=3),
                time_out=now - timedelta(hours=2), method="staff_scan",
                scanned_by=librarian,
            )
            Attendance.objects.create(
                student=visitor, time_in=now - timedelta(minutes=25),
                method="student_qr",
            )
            Notice.objects.create(
                recipient=reader,
                message="Sample notice: your prototype loan is due in one week.",
            )
            Announcement.objects.create(
                title="Prototype notice: sample data",
                body="This is a fictional announcement created for the Librix demo branch.",
                audience="all", created_by=librarian,
            )
            AuditLog.objects.create(
                actor=librarian, action="demo_data_seeded", object_type="DemoData",
                object_id="v1", detail={"books": len(book_specs), "sample_users": 4},
            )

        self.stdout.write(self.style.SUCCESS(
            "Demo data added: 3 books, 4 sample accounts, loans, a reservation, "
            "attendance, an announcement, and a notice."
        ))
        if created_logins:
            self.stdout.write("Temporary passwords for accounts created in this run:")
            for username, password in created_logins:
                self.stdout.write(f"  {username}: {password}")
        else:
            self.stdout.write("All demo accounts already existed; no passwords were changed.")
        self.stdout.write("Use only in a local demo database; these sample rows are fictional.")

    @staticmethod
    def _user(username, email, student_id, role, approved, created_logins, **fields):
        user = User.objects.filter(username=username).first()
        if user:
            if user.role != role or user.student_id != student_id:
                raise CommandError(f"Refusing to reuse non-demo account {username!r}.")
            return user

        password = secrets.token_urlsafe(18)
        user = User.objects.create_user(
            username=username, email=email, student_id=student_id,
            role=role, approved=approved, is_active=True, password=password,
            **fields,
        )
        created_logins.append((username, password))
        return user
