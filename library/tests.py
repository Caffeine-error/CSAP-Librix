from datetime import datetime, time, timedelta
from io import BytesIO
from io import StringIO
from uuid import uuid4
from django.core import signing
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from PIL import Image
from accounts.models import Course, User
from .models import (Announcement, Attendance, Book, BookCopy, Category, Loan, LibrarySchedule,
                     Notice, Reservation)
from .services import get_library_status

class LibrixWorkflowTests(TestCase):
    def setUp(self):
        self.course = Course.objects.create(name="Bachelor of Science in Nursing")
        self.admin = User.objects.create_user(username="admin1", password="test-pass-123", email="admin1@test.local", role="admin", approved=True, is_staff=True, is_superuser=True)
        self.librarian = User.objects.create_user(username="librarian1", password="test-pass-123", email="librarian1@test.local", role="librarian", approved=True)
        self.student = User.objects.create_user(username="student1", password="test-pass-123", email="student1@test.local", student_id="S-001", first_name="Test", last_name="Student", role="student", approved=True, course=self.course)
        self.student_two = User.objects.create_user(username="student2", password="test-pass-123", email="student2@test.local", student_id="S-002", first_name="Second", last_name="Student", role="student", approved=True, course=self.course)
        self.category = Category.objects.create(name="Nursing")
        self.book = Book.objects.create(title="Care in Practice", author="A. Writer", category=self.category)

    def make_png(self):
        image = Image.new("RGB", (40, 60), "#800000")
        out = BytesIO(); image.save(out, format="PNG")
        return SimpleUploadedFile("cover.png", out.getvalue(), content_type="image/png")

    def test_student_registration_is_approved_by_staff(self):
        pending = User.objects.create_user(username="pending", password="test-pass-123", email="pending@test.local", student_id="S-003", role="student", course=self.course)
        self.client.force_login(self.admin)
        response = self.client.post(f"/accounts/members/{pending.pk}/approve/")
        pending.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(pending.approved)
        self.assertTrue(pending.notices.exists())

    def test_book_cover_upload_and_student_write_permission(self):
        self.client.force_login(self.librarian)
        response = self.client.post("/books/new/", {"title":"New Cover Book", "author":"A. Writer", "copies":"1", "cover_image":self.make_png()})
        saved = Book.objects.get(title="New Cover Book")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(saved.cover_image.name.startswith("book_covers/"))
        self.assertEqual(saved.available_copies, 1)
        self.client.force_login(self.student)
        forbidden = self.client.get("/books/new/")
        self.assertEqual(forbidden.status_code, 403)

    def test_failed_cover_content_is_rejected(self):
        self.client.force_login(self.librarian)
        broken = SimpleUploadedFile("broken.png", b"not an image", content_type="image/png")
        response = self.client.post("/books/new/", {"title":"Invalid Cover", "author":"A. Writer", "copies":"1", "cover_image":broken})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Book.objects.filter(title="Invalid Cover").exists())

    def test_reservation_is_held_when_copy_returns_then_checked_out(self):
        copy = BookCopy.objects.create(book=self.book, barcode="COPY-001", status=BookCopy.Status.BORROWED)
        loan = Loan.objects.create(student=self.student_two, book=self.book, copy=copy, status=Loan.Status.BORROWED, borrowed_at=timezone.now(), due_at=timezone.localdate())
        reservation = Reservation.objects.create(student=self.student, book=self.book)
        self.client.force_login(self.librarian)
        response = self.client.post(f"/circulation/{loan.pk}/return/")
        reservation.refresh_from_db(); copy.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(reservation.ready)
        self.assertEqual(copy.status, BookCopy.Status.RESERVED)
        response = self.client.post(f"/reservations/{reservation.pk}/fulfill/")
        reservation.refresh_from_db(); copy.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertFalse(reservation.active)
        self.assertEqual(copy.status, BookCopy.Status.BORROWED)
        self.assertTrue(Loan.objects.filter(student=self.student, copy=copy, status=Loan.Status.BORROWED).exists())

    def test_student_entrance_qr_is_short_lived_and_replay_safe(self):
        LibrarySchedule.objects.create(weekday=timezone.localdate().weekday(), morning_open=time(0,0), afternoon_close=time(23,59))
        self.client.force_login(self.student)
        nonce = str(uuid4())
        token = signing.dumps({"library":"entrance", "nonce":nonce}, salt="library-entrance")
        response = self.client.post("/attendance/scan/", {"token":token})
        visit = Attendance.objects.get(student=self.student)
        self.assertEqual(response.status_code, 302)
        self.assertIsNone(visit.time_out)
        replay = self.client.post("/attendance/scan/", {"token":token})
        visit.refresh_from_db()
        self.assertEqual(replay.status_code, 302)
        self.assertIsNone(visit.time_out)
        fresh = signing.dumps({"library":"entrance", "nonce":str(uuid4())}, salt="library-entrance")
        self.client.post("/attendance/scan/", {"token":fresh})
        visit.refresh_from_db()
        self.assertIsNotNone(visit.time_out)

    def test_schedule_status_reports_lunch_break(self):
        today = timezone.localdate()
        LibrarySchedule.objects.create(weekday=today.weekday(), morning_open=time(8), lunch_start=time(12), lunch_end=time(13), afternoon_close=time(17))
        lunch_time = timezone.make_aware(datetime.combine(today, time(12,30)))
        self.assertEqual(get_library_status(lunch_time)["label"], "LUNCH BREAK")

    def test_report_exports_render_csv_and_pdf(self):
        BookCopy.objects.create(book=self.book, barcode="COPY-002")
        self.client.force_login(self.librarian)
        csv_response = self.client.get("/reports/inventory/csv/")
        pdf_response = self.client.get("/reports/inventory/pdf/")
        self.assertEqual(csv_response.status_code, 200)
        self.assertEqual(csv_response["Content-Type"], "text/csv; charset=utf-8")
        self.assertEqual(pdf_response.status_code, 200)
        self.assertEqual(pdf_response["Content-Type"], "application/pdf")

    def test_report_date_range_applies_to_activity_and_exports(self):
        today = timezone.localdate()
        old_time = timezone.make_aware(datetime.combine(today - timedelta(days=40), datetime.min.time()))
        Attendance.objects.create(student=self.student, time_in=timezone.now())
        Attendance.objects.create(student=self.student_two, time_in=old_time)
        self.client.force_login(self.librarian)
        response = self.client.get("/reports/", {"period":"custom", "start":today.isoformat(), "end":today.isoformat()})
        csv_response = self.client.get("/reports/attendance/csv/", {"period":"custom", "start":today.isoformat(), "end":today.isoformat()})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["data"]["attendance"], 1)
        self.assertEqual(csv_response.status_code, 200)
        self.assertEqual(len(csv_response.content.decode().splitlines()), 2)

    def test_admin_can_manage_librarians_permissions_and_courses(self):
        self.client.force_login(self.admin)
        response = self.client.post("/accounts/staff/", {"username":"newlibrarian", "email":"newlibrarian@test.local", "first_name":"New", "last_name":"Librarian", "password":"Strong!Pass1234"})
        staff = User.objects.get(username="newlibrarian")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(staff.role, User.Role.LIBRARIAN)
        self.client.post(f"/accounts/staff/{staff.pk}/permissions/", {"can_process_circulation":"on"})
        staff.refresh_from_db()
        self.assertTrue(staff.can_process_circulation)
        self.assertFalse(staff.can_manage_books)
        response = self.client.post("/accounts/courses/", {"name":"Bachelor of Library Science"})
        course = Course.objects.get(name="Bachelor of Library Science")
        self.assertEqual(response.status_code, 302)
        self.client.post(f"/accounts/courses/{course.pk}/toggle/")
        course.refresh_from_db()
        self.assertFalse(course.active)

    def test_librarian_task_permissions_are_enforced(self):
        self.librarian.can_view_reports = False
        self.librarian.can_manage_books = False
        self.librarian.save(update_fields=["can_view_reports", "can_manage_books"])
        self.client.force_login(self.librarian)
        self.assertEqual(self.client.get("/reports/").status_code, 403)
        self.assertEqual(self.client.get("/books/new/").status_code, 403)

    def test_registration_shows_active_courses_only(self):
        self.course.active = False
        self.course.save(update_fields=["active"])
        response = self.client.get("/accounts/register/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(self.course, response.context["courses"])

    def test_demo_seed_command_creates_sample_workflows_once(self):
        output = StringIO()
        call_command("seed_demo_data", stdout=output)
        self.assertEqual(Book.objects.filter(isbn__startswith="DEMO-LIBRIX-").count(), 3)
        self.assertEqual(User.objects.filter(username__startswith="demo.").count(), 4)
        self.assertTrue(Loan.objects.filter(status=Loan.Status.BORROWED, copy__barcode__startswith="DEMO-COPY-").exists())
        self.assertTrue(Loan.objects.filter(status=Loan.Status.REQUESTED, book__isbn="DEMO-LIBRIX-002").exists())
        self.assertTrue(Reservation.objects.filter(book__isbn="DEMO-LIBRIX-003", ready=True).exists())
        self.assertTrue(Attendance.objects.filter(student__username="demo.visitor", time_out__isnull=True).exists())
        initial_count = Book.objects.filter(isbn__startswith="DEMO-LIBRIX-").count()
        call_command("seed_demo_data", stdout=StringIO())
        self.assertEqual(Book.objects.filter(isbn__startswith="DEMO-LIBRIX-").count(), initial_count)

    def test_assistant_fallback_uses_actual_catalog_matches(self):
        self.client.force_login(self.student)
        response = self.client.post("/assistant/", {"question":"nursing"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("Care in Practice", response.context["answer"])

