from datetime import datetime, timedelta
from django.utils import timezone
from .models import Announcement, Attendance, BookCopy, LibraryClosure, LibraryPolicy, LibrarySchedule, Notice, Reservation

def get_library_status(now=None):
    now = now or timezone.localtime()
    today, clock = now.date(), now.time().replace(tzinfo=None)
    closure = LibraryClosure.objects.filter(date=today).first()
    if closure:
        if not closure.opens_at or not closure.closes_at:
            return {"label":"CLOSED", "detail":closure.name, "open":False, "next_change":"Check library announcements"}
        start, end, lunch_start, lunch_end = closure.opens_at, closure.closes_at, None, None
    else:
        schedule = LibrarySchedule.objects.filter(weekday=today.weekday()).first()
        if not schedule:
            return {"label":"HOURS NOT SET", "detail":"Ask the library desk for today’s hours.", "open":False, "next_change":""}
        if schedule.closed or not schedule.morning_open or not schedule.afternoon_close:
            return {"label":"CLOSED", "detail":"The library is closed today.", "open":False, "next_change":"Check the weekly schedule"}
        start, end, lunch_start, lunch_end = schedule.morning_open, schedule.afternoon_close, schedule.lunch_start, schedule.lunch_end
    if clock < start:
        return {"label":"CLOSED", "detail":f"Opens at {start:%I:%M %p}", "open":False, "next_change":f"Opening · {start:%I:%M %p}"}
    if clock >= end:
        return {"label":"CLOSED", "detail":"The library is closed for today.", "open":False, "next_change":"Check tomorrow’s hours"}
    if lunch_start and lunch_end and lunch_start <= clock < lunch_end:
        return {"label":"LUNCH BREAK", "detail":f"Reopens at {lunch_end:%I:%M %p}", "open":False, "next_change":f"Reopens · {lunch_end:%I:%M %p}"}
    if lunch_start and clock < lunch_start:
        next_time, next_label = lunch_start, "Lunch break"
    else:
        next_time, next_label = end, "Closing"
    return {"label":"OPEN", "detail":f"Until {next_time:%I:%M %p}", "open":True, "next_change":f"{next_label} · {next_time:%I:%M %p}"}

def policy():
    value, _ = LibraryPolicy.objects.get_or_create(singleton=1)
    return value

def release_next_reservation(book, copy_obj):
    """Offer a returned copy to the oldest waiting reservation, if one exists."""
    waiting = Reservation.objects.select_for_update().filter(book=book, active=True, ready=False).order_by("created_at").first()
    if not waiting:
        copy_obj.status = BookCopy.Status.AVAILABLE
        copy_obj.save(update_fields=["status"])
        return None
    hold_days = policy().reservation_hold_days
    waiting.ready = True
    waiting.expires_at = timezone.now() + timedelta(days=hold_days)
    waiting.save(update_fields=["ready", "expires_at"])
    copy_obj.status = BookCopy.Status.RESERVED
    copy_obj.save(update_fields=["status"])
    Notice.objects.create(recipient=waiting.student, message=f"{book.title} is ready for pickup. Please collect it within {hold_days} days.")
    return waiting

def visible_announcements(user):
    now = timezone.now()
    qs = Announcement.objects.filter(active_from__lte=now).filter(active_until__isnull=True) | Announcement.objects.filter(active_from__lte=now, active_until__gt=now)
    qs = qs.order_by("-created_at")
    if user.role == "student": qs = qs.filter(audience__in=["all", "students"])
    else: qs = qs.filter(audience__in=["all", "staff"])
    return qs[:5]

def close_stale_visits(day=None):
    """Close active visits for days that have ended, keeping the scheduled closing time."""
    day = day or timezone.localdate() - timedelta(days=1)
    qs = Attendance.objects.filter(time_out__isnull=True, time_in__date__lt=day + timedelta(days=1))
    closed = 0
    for visit in qs.select_related("student"):
        closure = LibraryClosure.objects.filter(date=visit.time_in.astimezone(timezone.get_current_timezone()).date()).first()
        schedule = LibrarySchedule.objects.filter(weekday=visit.time_in.astimezone(timezone.get_current_timezone()).weekday()).first()
        closing = closure.closes_at if closure and closure.closes_at else (schedule.afternoon_close if schedule and not schedule.closed else None)
        local_in = timezone.localtime(visit.time_in)
        close_at = timezone.make_aware(datetime.combine(local_in.date(), closing or datetime.max.time().replace(microsecond=0)))
        if close_at > local_in: close_at = local_in + timedelta(minutes=1)
        visit.time_out = close_at
        visit.save(update_fields=["time_out"])
        closed += 1
    return closed
