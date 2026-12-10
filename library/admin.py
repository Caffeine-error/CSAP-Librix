from django.contrib import admin
from .models import (Announcement, Attendance, AttendanceToken, AuditLog, BackupRecord, Book, BookCopy,
                     Category, ChatExchange, LibraryClosure, LibraryPolicy, LibrarySchedule, Loan, Notice,
                     QrUse, Reservation)

@admin.register(LibrarySchedule)
class LibraryScheduleAdmin(admin.ModelAdmin):
    list_display = ("weekday", "closed", "morning_open", "lunch_start", "lunch_end", "afternoon_close")
    ordering = ("weekday",)

@admin.register(Reservation)
class ReservationAdmin(admin.ModelAdmin):
    list_display = ("student", "book", "active", "ready", "created_at", "expires_at")
    list_filter = ("active", "ready")

@admin.register(Announcement)
class AnnouncementAdmin(admin.ModelAdmin):
    list_display = ("title", "audience", "active_from", "active_until")
    list_filter = ("audience",)

@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "actor", "action", "object_type", "object_id")
    list_filter = ("action", "object_type")
    readonly_fields = ("actor", "action", "object_type", "object_id", "detail", "created_at")

admin.site.register([Book, BookCopy, Category, Loan, Attendance, Notice, ChatExchange, LibraryClosure,
                     LibraryPolicy, AttendanceToken, QrUse, BackupRecord])
