from django.contrib.auth.models import AbstractUser
from django.db import models
import uuid
class Course(models.Model):
    name = models.CharField(max_length=160, unique=True)
    active = models.BooleanField(default=True)
    def __str__(self): return self.name
class User(AbstractUser):
    email = models.EmailField(unique=True)
    class Role(models.TextChoices):
        ADMIN = "admin", "Administrator"
        LIBRARIAN = "librarian", "Librarian"
        STUDENT = "student", "Student"
    role = models.CharField(max_length=12, choices=Role.choices, default=Role.STUDENT, db_index=True)
    student_id = models.CharField(max_length=32, unique=True, null=True, blank=True)
    middle_name = models.CharField(max_length=80, blank=True)
    contact_number = models.CharField(max_length=32, blank=True)
    year_level = models.PositiveSmallIntegerField(null=True, blank=True)
    course = models.ForeignKey(Course, null=True, blank=True, on_delete=models.SET_NULL, related_name="students")
    approved = models.BooleanField(default=False, db_index=True)
    email_verified = models.BooleanField(default=True)
    email_verification_nonce = models.UUIDField(default=uuid.uuid4, editable=False)
    email_notifications = models.BooleanField(default=False)
    sms_notifications = models.BooleanField(default=False)
    can_manage_books = models.BooleanField(default=True)
    can_process_circulation = models.BooleanField(default=True)
    can_scan_attendance = models.BooleanField(default=True)
    can_manage_inventory = models.BooleanField(default=True)
    can_view_reports = models.BooleanField(default=True)
    def __str__(self): return self.get_full_name() or self.username
