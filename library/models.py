from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.db import models
import uuid
from django.utils import timezone
class Category(models.Model):
    name = models.CharField(max_length=80, unique=True)
    def __str__(self): return self.name
def cover_path(instance, filename): return f"book_covers/{uuid.uuid4().hex}.{filename.rsplit('.', 1)[-1].lower()}"
class Book(models.Model):
    isbn = models.CharField(max_length=20, blank=True, db_index=True)
    title = models.CharField(max_length=220, db_index=True)
    author = models.CharField(max_length=180, db_index=True)
    publisher = models.CharField(max_length=160, blank=True)
    publication_year = models.PositiveSmallIntegerField(null=True, blank=True)
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.SET_NULL, related_name="books")
    description = models.TextField(blank=True)
    cover_image = models.ImageField(upload_to=cover_path, blank=True, null=True, validators=[FileExtensionValidator(["jpg", "jpeg", "png", "webp"])])
    archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    @property
    def available_copies(self): return self.copies.filter(status=BookCopy.Status.AVAILABLE).count()
    @property
    def total_copies(self): return self.copies.count()
    def __str__(self): return self.title
class BookCopy(models.Model):
    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        BORROWED = "borrowed", "Borrowed"
        RESERVED = "reserved", "Reserved"
        DAMAGED = "damaged", "Damaged"
        LOST = "lost", "Lost"
    book = models.ForeignKey(Book, on_delete=models.PROTECT, related_name="copies")
    barcode = models.CharField(max_length=40, unique=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.AVAILABLE, db_index=True)
    condition = models.CharField(max_length=80, default="Good")
    acquired_on = models.DateField(default=timezone.localdate)
    def __str__(self): return f"{self.book.title} · {self.barcode}"
class Loan(models.Model):
    class Status(models.TextChoices):
        REQUESTED = "requested", "Requested"
        BORROWED = "borrowed", "Borrowed"
        RETURNED = "returned", "Returned"
        REJECTED = "rejected", "Rejected"
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="loans")
    book = models.ForeignKey(Book, on_delete=models.PROTECT, related_name="loan_requests")
    copy = models.ForeignKey(BookCopy, null=True, blank=True, on_delete=models.PROTECT, related_name="loans")
    status = models.CharField(max_length=12, choices=Status.choices, default="requested", db_index=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    borrowed_at = models.DateTimeField(null=True, blank=True)
    due_at = models.DateField(null=True, blank=True)
    returned_at = models.DateTimeField(null=True, blank=True)
    processed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="processed_loans")
class Reservation(models.Model):
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reservations")
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name="reservations")
    created_at = models.DateTimeField(auto_now_add=True)
    active = models.BooleanField(default=True)
    ready = models.BooleanField(default=False)
    expires_at = models.DateTimeField(null=True, blank=True)
class Attendance(models.Model):
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="visits")
    time_in = models.DateTimeField(default=timezone.now, db_index=True)
    time_out = models.DateTimeField(null=True, blank=True)
    method = models.CharField(max_length=12, choices=[("student_qr", "Student QR"), ("staff_scan", "Staff scan")])
    scanned_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="scanned_visits")
    class Meta: indexes = [models.Index(fields=["student", "time_out"])]

class LibrarySchedule(models.Model):
    weekday = models.PositiveSmallIntegerField(unique=True, choices=[(0,"Monday"),(1,"Tuesday"),(2,"Wednesday"),(3,"Thursday"),(4,"Friday"),(5,"Saturday"),(6,"Sunday")])
    morning_open = models.TimeField(null=True, blank=True)
    lunch_start = models.TimeField(null=True, blank=True)
    lunch_end = models.TimeField(null=True, blank=True)
    afternoon_close = models.TimeField(null=True, blank=True)
    closed = models.BooleanField(default=False)
    class Meta: ordering = ["weekday"]
    def __str__(self): return self.get_weekday_display()

class LibraryClosure(models.Model):
    date = models.DateField(unique=True, db_index=True)
    name = models.CharField(max_length=140)
    opens_at = models.TimeField(null=True, blank=True)
    closes_at = models.TimeField(null=True, blank=True)
    def __str__(self): return f"{self.date}: {self.name}"

class LibraryPolicy(models.Model):
    singleton = models.PositiveSmallIntegerField(default=1, unique=True, editable=False)
    borrowing_days = models.PositiveSmallIntegerField(default=14)
    max_active_loans = models.PositiveSmallIntegerField(default=3)
    reservation_hold_days = models.PositiveSmallIntegerField(default=3)
    def __str__(self): return "Library borrowing policy"

class Notice(models.Model):
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notices")
    message = models.CharField(max_length=240)
    created_at = models.DateTimeField(auto_now_add=True)
    read = models.BooleanField(default=False)
    email_sent_at = models.DateTimeField(null=True, blank=True)
    sms_sent_at = models.DateTimeField(null=True, blank=True)

class Announcement(models.Model):
    title = models.CharField(max_length=160)
    body = models.TextField()
    active_from = models.DateTimeField(default=timezone.now)
    active_until = models.DateTimeField(null=True, blank=True)
    audience = models.CharField(max_length=12, choices=[("all","Everyone"),("students","Students"),("staff","Staff")], default="all")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    def __str__(self): return self.title

class AuditLog(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="audit_events")
    action = models.CharField(max_length=80, db_index=True)
    object_type = models.CharField(max_length=80, blank=True)
    object_id = models.CharField(max_length=80, blank=True)
    detail = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    class Meta: ordering = ["-created_at"]

class AttendanceToken(models.Model):
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="attendance_tokens")
    token_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    expires_at = models.DateTimeField(db_index=True)
    consumed_at = models.DateTimeField(null=True, blank=True)

class QrUse(models.Model):
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    entrance_nonce = models.UUIDField()
    used_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["student", "entrance_nonce"], name="unique_student_entrance_qr_use")]

class ChatExchange(models.Model):
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="library_chats")
    question = models.CharField(max_length=500)
    answer = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

class BackupRecord(models.Model):
    filename = models.CharField(max_length=180, unique=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    size_bytes = models.PositiveBigIntegerField(default=0)
    def __str__(self): return self.filename
