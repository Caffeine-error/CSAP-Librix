import csv
import json
import os
import shutil
import stat
import tempfile
import uuid
import zipfile
from django.db.models import Count
from datetime import datetime, time, timedelta
from io import BytesIO, StringIO
from pathlib import Path, PurePosixPath
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.db import transaction
from django.http import FileResponse, HttpResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone, dateparse
from django.views.decorators.http import require_POST
from accounts.models import User
from .models import (Announcement, Attendance, AttendanceToken, AuditLog, BackupRecord, Book, BookCopy,
                     LibraryClosure, LibraryPolicy, LibrarySchedule, Loan, Notice, QrUse, Reservation)
from .services import get_library_status, policy, release_next_reservation, visible_announcements

def staff_required(user, capability=None):
    if not user.is_authenticated or user.role not in (User.Role.ADMIN, User.Role.LIBRARIAN): raise PermissionDenied
    if capability and user.role == User.Role.LIBRARIAN and not getattr(user, capability, False): raise PermissionDenied

def admin_required(user):
    if not user.is_authenticated or user.role != User.Role.ADMIN: raise PermissionDenied

@login_required
def notifications(request):
    notices = request.user.notices.order_by("-created_at")[:100]
    return render(request, "notifications.html", {"notices": notices, "announcements": visible_announcements(request.user)})

@login_required
@require_POST
def notification_preferences(request):
    wants_sms = request.POST.get("sms_notifications") == "on"
    phone = request.POST.get("contact_number", "").strip()[:32]
    if wants_sms and not phone:
        messages.error(request, "Add a contact number before enabling text notifications.")
        return redirect("notifications")
    user = request.user
    user.email_notifications = request.POST.get("email_notifications") == "on"
    user.sms_notifications = wants_sms
    user.contact_number = phone
    user.save(update_fields=["email_notifications", "sms_notifications", "contact_number"])
    messages.success(request, "Notification preferences saved.")
    return redirect("notifications")

@login_required
@require_POST
def mark_notices_read(request):
    request.user.notices.filter(read=False).update(read=True)
    messages.success(request, "Your notifications are marked as read.")
    return redirect("notifications")

@login_required
def reservations(request):
    staff_required(request.user, "can_process_circulation")
    now = timezone.now()
    expired = Reservation.objects.filter(active=True, ready=True, expires_at__lt=now).select_related("book")
    for item in expired:
        with transaction.atomic():
            item.active, item.ready = False, False
            item.save(update_fields=["active", "ready"])
            copy_obj = BookCopy.objects.select_for_update().filter(book=item.book, status=BookCopy.Status.RESERVED).first()
            if copy_obj: release_next_reservation(item.book, copy_obj)
    items = Reservation.objects.select_related("student", "book").order_by("ready", "created_at")
    return render(request, "reservations.html", {"items": items})

@login_required
def my_reservations(request):
    if request.user.role != User.Role.STUDENT or not request.user.approved or not request.user.email_verified: raise PermissionDenied
    items = Reservation.objects.filter(student=request.user).select_related("book").order_by("-created_at")
    return render(request, "reservations.html", {"items": items, "student_view": True})

@login_required
@require_POST
def reservation_action(request, reservation_id, action):
    item = get_object_or_404(Reservation.objects.select_related("book", "student"), pk=reservation_id)
    staff = request.user.role in (User.Role.ADMIN, User.Role.LIBRARIAN)
    if staff: staff_required(request.user, "can_process_circulation")
    if not staff and (request.user.role != User.Role.STUDENT or item.student_id != request.user.pk): raise PermissionDenied
    if action == "fulfill":
        if not staff or not item.active or not item.ready: raise PermissionDenied
        if Loan.objects.filter(student=item.student, status__in=[Loan.Status.REQUESTED, Loan.Status.BORROWED]).count() >= policy().max_active_loans:
            messages.error(request, "This student has reached the active-loan limit; review their current loans first.")
            return redirect("reservations")
        with transaction.atomic():
            copy_obj = BookCopy.objects.select_for_update().filter(book=item.book, status=BookCopy.Status.RESERVED).first()
            if not copy_obj:
                messages.error(request, "No held copy is available for this reservation.")
            else:
                due = timezone.localdate() + timedelta(days=policy().borrowing_days)
                Loan.objects.create(student=item.student, book=item.book, copy=copy_obj, status=Loan.Status.BORROWED, borrowed_at=timezone.now(), due_at=due, processed_by=request.user)
                copy_obj.status = BookCopy.Status.BORROWED; copy_obj.save(update_fields=["status"])
                item.active = False; item.save(update_fields=["active"])
                Notice.objects.create(recipient=item.student, message=f"Your reservation is checked out. Please return by {due:%b %d}.")
                AuditLog.objects.create(actor=request.user, action="reservation_fulfilled", object_type="Reservation", object_id=str(item.pk))
                messages.success(request, "Reservation fulfilled and loan started.")
    elif action == "cancel":
        if not item.active: messages.info(request, "This reservation is already complete.")
        else:
            with transaction.atomic():
                was_ready = item.ready
                item.active, item.ready = False, False; item.save(update_fields=["active", "ready"])
                if was_ready:
                    copy_obj = BookCopy.objects.select_for_update().filter(book=item.book, status=BookCopy.Status.RESERVED).first()
                    if copy_obj: release_next_reservation(item.book, copy_obj)
                if staff: AuditLog.objects.create(actor=request.user, action="reservation_cancelled", object_type="Reservation", object_id=str(item.pk))
            messages.success(request, "Reservation cancelled.")
    else: raise PermissionDenied
    return redirect("reservations" if staff else "my_reservations")

@login_required
def hours(request):
    admin_required(request.user)
    weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    if request.method == "POST":
        schedule_errors, pending_rows = [], []
        for day, name in enumerate(weekdays):
            def parsed(field):
                value = request.POST.get(f"d{day}_{field}", "")
                return time.fromisoformat(value) if value else None
            row, _ = LibrarySchedule.objects.get_or_create(weekday=day)
            row.closed = request.POST.get(f"d{day}_closed") == "on"
            row.morning_open, row.lunch_start = parsed("open"), parsed("lunch_start")
            row.lunch_end, row.afternoon_close = parsed("lunch_end"), parsed("close")
            if not row.closed:
                if not row.morning_open or not row.afternoon_close: schedule_errors.append(f"{name}: opening and closing times are required, or mark the day closed.")
                elif bool(row.lunch_start) != bool(row.lunch_end): schedule_errors.append(f"{name}: enter both lunch times or leave both blank.")
                elif row.lunch_start and row.lunch_end and not (row.morning_open < row.lunch_start < row.lunch_end < row.afternoon_close): schedule_errors.append(f"{name}: times must be in opening, lunch, reopening, closing order.")
                elif not row.lunch_start and row.morning_open >= row.afternoon_close: schedule_errors.append(f"{name}: closing time must follow opening time.")
            pending_rows.append(row)
        if schedule_errors:
            for error in schedule_errors: messages.error(request, error)
            return redirect("library_hours")
        for row in pending_rows: row.save()
        if request.POST.get("closure_date") and request.POST.get("closure_name"):
            opens, closes = time.fromisoformat(request.POST["closure_open"]) if request.POST.get("closure_open") else None, time.fromisoformat(request.POST["closure_close"]) if request.POST.get("closure_close") else None
            if bool(opens) != bool(closes) or (opens and closes and opens >= closes):
                messages.error(request, "For special opening hours, enter both an opening and closing time in order.")
                return redirect("library_hours")
            LibraryClosure.objects.update_or_create(date=request.POST["closure_date"], defaults={"name":request.POST["closure_name"], "opens_at":opens, "closes_at":closes})
        AuditLog.objects.create(actor=request.user, action="library_hours_updated", object_type="LibrarySchedule")
        messages.success(request, "Library hours saved.")
        return redirect("library_hours")
    rows = {row.weekday:row for row in LibrarySchedule.objects.all()}
    days = [(index, name, rows.get(index)) for index, name in enumerate(weekdays)]
    return render(request, "hours.html", {"days":days, "closures":LibraryClosure.objects.order_by("date"), "status":get_library_status()})

@login_required
@require_POST
def delete_closure(request, closure_id):
    admin_required(request.user)
    item = get_object_or_404(LibraryClosure, pk=closure_id)
    AuditLog.objects.create(actor=request.user, action="library_closure_deleted", object_type="LibraryClosure", object_id=str(item.pk), detail={"date":item.date.isoformat(),"name":item.name})
    item.delete(); messages.success(request, "Closure removed.")
    return redirect("library_hours")

@login_required
def policy_settings(request):
    admin_required(request.user)
    settings_row = policy()
    if request.method == "POST":
        try:
            settings_row.borrowing_days = max(1, min(90, int(request.POST.get("borrowing_days", 14))))
            settings_row.max_active_loans = max(1, min(20, int(request.POST.get("max_active_loans", 3))))
            settings_row.reservation_hold_days = max(1, min(30, int(request.POST.get("reservation_hold_days", 3))))
            settings_row.save()
            AuditLog.objects.create(actor=request.user, action="library_policy_updated", object_type="LibraryPolicy")
            messages.success(request, "Borrowing policy saved.")
        except ValueError: messages.error(request, "Enter a whole number for each policy value.")
        return redirect("library_policy")
    return render(request, "policy.html", {"policy":settings_row})

@login_required
def announcement_list(request):
    admin_required(request.user)
    if request.method == "POST":
        title, body = request.POST.get("title", "").strip(), request.POST.get("body", "").strip()
        if not title or not body: messages.error(request, "Title and message are required.")
        else:
            starts = dateparse.parse_datetime(request.POST.get("active_from", "")) if request.POST.get("active_from") else timezone.now()
            ends = dateparse.parse_datetime(request.POST.get("active_until", "")) if request.POST.get("active_until") else None
            if starts and timezone.is_naive(starts): starts = timezone.make_aware(starts)
            if ends and timezone.is_naive(ends): ends = timezone.make_aware(ends)
            if not starts or (ends and ends <= starts):
                messages.error(request, "Enter valid announcement dates; the end must follow the start.")
                return redirect("announcements")
            audience = request.POST.get("audience", "all")
            if audience not in ("all", "students", "staff"): raise PermissionDenied
            item = Announcement.objects.create(title=title[:160], body=body, audience=audience, active_from=starts, active_until=ends, created_by=request.user)
            AuditLog.objects.create(actor=request.user, action="announcement_created", object_type="Announcement", object_id=str(item.pk))
            messages.success(request, "Announcement published.")
        return redirect("announcements")
    return render(request, "announcements.html", {"items":Announcement.objects.order_by("-created_at")[:100]})

@login_required
@require_POST
def delete_announcement(request, announcement_id):
    admin_required(request.user)
    item = get_object_or_404(Announcement, pk=announcement_id)
    AuditLog.objects.create(actor=request.user, action="announcement_deleted", object_type="Announcement", object_id=str(item.pk))
    item.delete(); messages.success(request, "Announcement removed.")
    return redirect("announcements")

@login_required
def copy_inventory(request):
    staff_required(request.user, "can_manage_inventory")
    books = Book.objects.filter(archived=False).order_by("title")
    copies = BookCopy.objects.select_related("book").order_by("book__title", "barcode")
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "add":
            book = get_object_or_404(Book, pk=request.POST.get("book"))
            count = max(1, min(50, int(request.POST.get("count", 1))))
            BookCopy.objects.bulk_create([BookCopy(book=book, barcode=f"CSAP-{uuid.uuid4().hex[:10].upper()}") for _ in range(count)])
            AuditLog.objects.create(actor=request.user, action="book_copies_added", object_type="Book", object_id=str(book.pk), detail={"count":count})
            messages.success(request, f"Added {count} physical copy/copies.")
        else:
            copy_obj = get_object_or_404(BookCopy, pk=request.POST.get("copy_id"))
            if copy_obj.status == BookCopy.Status.BORROWED: messages.error(request, "A borrowed copy must be returned through circulation.")
            else:
                new_status = request.POST.get("status")
                if new_status not in BookCopy.Status.values: raise PermissionDenied
                old = copy_obj.status
                copy_obj.status, copy_obj.condition = new_status, request.POST.get("condition", "Good")[:80]
                copy_obj.save(update_fields=["status", "condition"])
                AuditLog.objects.create(actor=request.user, action="copy_status_updated", object_type="BookCopy", object_id=str(copy_obj.pk), detail={"from":old,"to":new_status})
                messages.success(request, "Copy details saved.")
        return redirect("copy_inventory")
    return render(request, "inventory.html", {"books":books, "copies":copies, "statuses":BookCopy.Status.choices})

@login_required
@require_POST
def archive_book(request, book_id):
    staff_required(request.user, "can_manage_books")
    book = get_object_or_404(Book, pk=book_id)
    if book.copies.filter(status__in=[BookCopy.Status.BORROWED, BookCopy.Status.RESERVED]).exists() or book.reservations.filter(active=True).exists():
        messages.error(request, "This title has borrowed copies or active reservations and cannot be archived yet.")
    else:
        book.archived = True; book.save(update_fields=["archived"])
        AuditLog.objects.create(actor=request.user, action="book_archived", object_type="Book", object_id=str(book.pk))
        messages.success(request, "Book archived; its inventory history was preserved.")
    return redirect("catalog")

@login_required
def reports(request):
    staff_required(request.user, "can_view_reports")
    start_date, end_date, period = _report_window(request)
    visits = Attendance.objects.all()
    loans = Loan.objects.all()
    if start_date: visits = visits.filter(time_in__date__gte=start_date); loans = loans.filter(requested_at__date__gte=start_date)
    if end_date: visits = visits.filter(time_in__date__lte=end_date); loans = loans.filter(requested_at__date__lte=end_date)
    data = {"attendance":visits.count(), "inside":Attendance.objects.filter(time_out__isnull=True).count(), "loans":loans.count(), "overdue":Loan.objects.filter(status="borrowed", due_at__lt=timezone.localdate()).count(), "copies":BookCopy.objects.count(), "available":BookCopy.objects.filter(status="available").count(), "students":User.objects.filter(role="student", approved=True).count()}
    by_course = list(User.objects.filter(role="student", approved=True).values("course__name").annotate(total=Count("id")).order_by("course__name"))
    chart_data = {"labels":[row["course__name"] or "No course assigned" for row in by_course], "values":[row["total"] for row in by_course]}
    return render(request, "reports.html", {"data":data,"by_course":by_course,"course_chart":chart_data,"start_date":start_date,"end_date":end_date,"period":period})

@login_required
@require_POST
def correct_attendance(request, attendance_id):
    staff_required(request.user, "can_scan_attendance")
    item = get_object_or_404(Attendance.objects.select_related("student"), pk=attendance_id)
    reason = request.POST.get("reason", "").strip()
    if not reason:
        messages.error(request, "A reason is required for an attendance correction.")
        return redirect("attendance")
    before = {"time_in":item.time_in.isoformat(), "time_out":item.time_out.isoformat() if item.time_out else None}
    try:
        raw_in, raw_out = request.POST.get("time_in", ""), request.POST.get("time_out", "")
        new_in = timezone.make_aware(datetime.fromisoformat(raw_in)) if raw_in else None
        new_out = timezone.make_aware(datetime.fromisoformat(raw_out)) if raw_out else None
        if new_in is None or (new_out and new_out < new_in): raise ValueError
    except ValueError:
        messages.error(request, "Enter a valid time range; time-out cannot precede time-in.")
        return redirect("attendance")
    item.time_in, item.time_out = new_in, new_out
    item.save(update_fields=["time_in", "time_out"])
    AuditLog.objects.create(actor=request.user, action="attendance_corrected", object_type="Attendance", object_id=str(item.pk), detail={"before":before,"after":{"time_in":new_in.isoformat(),"time_out":new_out.isoformat() if new_out else None},"reason":reason[:500]})
    messages.success(request, "Attendance corrected and logged.")
    return redirect("attendance")

def _report_window(request):
    today = timezone.localdate()
    period = request.GET.get("period", "month")
    start_date = dateparse.parse_date(request.GET.get("start", "")) if request.GET.get("start") else None
    end_date = dateparse.parse_date(request.GET.get("end", "")) if request.GET.get("end") else None
    if period == "day": start_date = end_date = today
    elif period == "week": start_date, end_date = today - timedelta(days=today.weekday()), today
    elif period == "month": start_date, end_date = today.replace(day=1), today
    elif period == "all": start_date, end_date = None, None
    elif period == "custom":
        if not start_date and not end_date: start_date = end_date = today
        elif not start_date: start_date = end_date
        elif not end_date: end_date = today
    else: period = "month"; start_date, end_date = today.replace(day=1), today
    if start_date and end_date and start_date > end_date:
        start_date, end_date = end_date, start_date
    return start_date, end_date, period

def _report_rows(kind, start_date=None, end_date=None):
    if kind == "attendance":
        headers = ["Student ID","Student","Course","Time in","Time out","Method","Scanned by"]
        qs = Attendance.objects.select_related("student__course","scanned_by")
        if start_date: qs = qs.filter(time_in__date__gte=start_date)
        if end_date: qs = qs.filter(time_in__date__lte=end_date)
        rows = qs.order_by("-time_in").values_list("student__student_id","student__first_name","student__last_name","student__course__name","time_in","time_out","method","scanned_by__username")
        return headers, ((sid, f"{first} {last}".strip(),course,tin,tout,method,scanner) for sid,first,last,course,tin,tout,method,scanner in rows)
    if kind == "circulation":
        headers = ["Student ID","Student","Title","Copy barcode","Status","Requested","Due","Returned"]
        qs = Loan.objects.select_related("student","book","copy")
        if start_date: qs = qs.filter(requested_at__date__gte=start_date)
        if end_date: qs = qs.filter(requested_at__date__lte=end_date)
        rows = qs.order_by("-requested_at").values_list("student__student_id","student__first_name","student__last_name","book__title","copy__barcode","status","requested_at","due_at","returned_at")
        return headers, ((sid,f"{first} {last}".strip(),title,barcode,status,requested,due,returned) for sid,first,last,title,barcode,status,requested,due,returned in rows)
    if kind == "students":
        headers = ["Student ID","First name","Last name","Email","Course","Year","Approved","Active"]
        rows = User.objects.filter(role="student").select_related("course").order_by("last_name").values_list("student_id","first_name","last_name","email","course__name","year_level","approved","is_active")
        return headers, rows
    headers = ["Title","Author","ISBN","Category","Barcode","Copy status","Condition","Acquired"]
    rows = BookCopy.objects.select_related("book__category").order_by("book__title").values_list("book__title","book__author","book__isbn","book__category__name","barcode","status","condition","acquired_on")
    return headers, rows

@login_required
def export_report(request, kind, fmt):
    staff_required(request.user, "can_view_reports")
    if kind not in ("attendance","circulation","students","inventory") or fmt not in ("csv","pdf"): raise Http404
    start_date, end_date, period = _report_window(request)
    headers, rows = _report_rows(kind, start_date, end_date)
    if fmt == "csv":
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="csap-{kind}-{timezone.localdate()}.csv"'
        writer = csv.writer(response); writer.writerow(headers); writer.writerows(rows)
        AuditLog.objects.create(actor=request.user, action="report_exported", object_type=kind, detail={"format":"csv"})
        return response
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph
    buffer = BytesIO(); doc = SimpleDocTemplate(buffer, pagesize=landscape(letter), title=f"CSAP {kind.title()} Report")
    styles = getSampleStyleSheet()
    table_rows = [[Paragraph(str(value), styles["BodyText"]) for value in headers]]
    table_rows.extend([[Paragraph(str(value or "—"), styles["BodyText"]) for value in row] for row in rows])
    table = Table(table_rows, repeatRows=1)
    table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#800000")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.35,colors.HexColor("#ddd6cb")),("VALIGN",(0,0),(-1,-1),"TOP"),("FONTSIZE",(0,0),(-1,-1),7),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#faf8f4")])]))
    doc.build([Paragraph(f"CSAP LIBRIX · {kind.title()} Report · {timezone.localdate():%B %d, %Y}",styles["Title"]),table])
    AuditLog.objects.create(actor=request.user, action="report_exported", object_type=kind, detail={"format":"pdf"})
    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="csap-{kind}-{timezone.localdate()}.pdf"'
    return response

@login_required
def audit_log(request):
    admin_required(request.user)
    entries = list(AuditLog.objects.select_related("actor")[:250])
    for entry in entries: entry.actor_label = (entry.actor.get_full_name() or entry.actor.username) if entry.actor_id else "System"
    return render(request, "audit.html", {"entries":entries})

def _backup_dir():
    path = Path(settings.BASE_DIR) / "private_backups"
    path.mkdir(parents=True, exist_ok=True)
    return path

def _create_backup(actor):
    name = f"csap-librix-{timezone.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}.zip"
    target = _backup_dir() / name
    buffer = StringIO()
    call_command("dumpdata", format="json", indent=2, natural_foreign=True, natural_primary=True, exclude=["contenttypes", "sessions"], stdout=buffer)
    database_payload = buffer.getvalue().encode("utf-8")
    media_root = Path(settings.MEDIA_ROOT)
    media_files = sorted(path for path in media_root.rglob("*") if path.is_file() and not path.is_symlink()) if media_root.exists() else []
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr("database.json", database_payload)
            for media_file in media_files:
                relative = media_file.relative_to(media_root).as_posix()
                archive.write(media_file, f"media/{relative}")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    size_bytes = target.stat().st_size
    record = BackupRecord.objects.create(filename=name, created_by=actor, size_bytes=size_bytes)
    AuditLog.objects.create(actor=actor, action="database_backup_created", object_type="BackupRecord", object_id=str(record.pk), detail={"size_bytes":size_bytes,"media_files":len(media_files)})
    return record

def _sync_backup_records():
    for file in [*_backup_dir().glob("csap-librix-*.json"), *_backup_dir().glob("csap-librix-*.zip")]:
        BackupRecord.objects.get_or_create(filename=file.name, defaults={"size_bytes":file.stat().st_size})

def _read_backup(path):
    if path.suffix.lower() != ".zip":
        payload = path.read_bytes()
        json.loads(payload.decode("utf-8"))
        return payload, None

    with zipfile.ZipFile(path, "r") as archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if len(names) != len(set(names)) or names.count("database.json") != 1:
            raise ValueError("The backup archive has duplicate paths or no database fixture.")
        media_entries, expanded_bytes = [], 0
        for info in infos:
            name = info.filename
            if name == "database.json":
                continue
            if name == "media/" and info.is_dir():
                continue
            if not name.startswith("media/") or "\\" in name or ":" in name:
                raise ValueError("The backup archive contains an unexpected path.")
            relative = PurePosixPath(name).parts[1:]
            mode = info.external_attr >> 16
            if not relative or PurePosixPath(name).is_absolute() or any(part in ("", ".", "..") for part in relative) or stat.S_ISLNK(mode):
                raise ValueError("The backup archive contains an unsafe media path.")
            if not info.is_dir():
                expanded_bytes += info.file_size
                if info.file_size > 50 * 1024 * 1024 or expanded_bytes > 2 * 1024 * 1024 * 1024:
                    raise ValueError("The backup media exceeds safe restore limits.")
                media_entries.append(name)
        if archive.testzip() is not None:
            raise ValueError("The backup archive failed its integrity check.")
        database_payload = archive.read("database.json")
        json.loads(database_payload.decode("utf-8"))
        return database_payload, media_entries

def _stage_media_restore(archive_path, media_entries):
    media_root = Path(settings.MEDIA_ROOT).resolve()
    media_root.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".librix-media-restore-", dir=media_root.parent))
    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            for name in media_entries:
                relative = PurePosixPath(name).parts[1:]
                target = stage.joinpath(*relative)
                resolved = target.resolve()
                if not resolved.is_relative_to(stage.resolve()):
                    raise ValueError("The backup archive contains an unsafe media path.")
                resolved.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name, "r") as source, resolved.open("wb") as destination:
                    shutil.copyfileobj(source, destination)
        return stage
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise

def _swap_media_root(stage):
    media_root = Path(settings.MEDIA_ROOT).resolve()
    old_root = media_root.with_name(f".{media_root.name}.pre-restore-{uuid.uuid4().hex}")
    moved_old = False
    try:
        if media_root.exists():
            media_root.replace(old_root)
            moved_old = True
        stage.replace(media_root)
    except Exception:
        if moved_old and old_root.exists() and not media_root.exists():
            old_root.replace(media_root)
        raise
    return old_root if moved_old else None

def _rollback_media_swap(old_root):
    media_root = Path(settings.MEDIA_ROOT).resolve()
    if media_root.exists(): shutil.rmtree(media_root, ignore_errors=True)
    if old_root and old_root.exists(): old_root.replace(media_root)

@login_required
def backup_center(request):
    if request.user.role != User.Role.ADMIN or not request.user.is_superuser: raise PermissionDenied
    if request.method == "POST" and request.POST.get("action") == "create":
        record = _create_backup(request.user); messages.success(request, f"Database backup created: {record.filename}"); return redirect("backup_center")
    backups = list(BackupRecord.objects.select_related("created_by").order_by("-created_at")[:100])
    for item in backups: item.creator_label = (item.created_by.get_full_name() or item.created_by.username) if item.created_by_id else "—"
    return render(request, "backups.html", {"backups":backups})

@login_required
def download_backup(request, backup_id):
    if request.user.role != User.Role.ADMIN or not request.user.is_superuser: raise PermissionDenied
    record = get_object_or_404(BackupRecord, pk=backup_id)
    path = _backup_dir() / record.filename
    if not path.is_file(): raise Http404
    AuditLog.objects.create(actor=request.user, action="database_backup_downloaded", object_type="BackupRecord", object_id=str(record.pk))
    media_type = "application/zip" if path.suffix.lower() == ".zip" else "application/json"
    return FileResponse(path.open("rb"), as_attachment=True, filename=record.filename, content_type=media_type)

@login_required
@require_POST
def restore_backup(request, backup_id):
    if request.user.role != User.Role.ADMIN or not request.user.is_superuser: raise PermissionDenied
    if request.POST.get("confirm_text") != "RESTORE CSAP LIBRIX":
        messages.error(request, "Type RESTORE CSAP LIBRIX exactly to confirm."); return redirect("backup_center")
    record = get_object_or_404(BackupRecord, pk=backup_id)
    path = _backup_dir() / record.filename
    if not path.is_file(): raise Http404
    media_stage = None
    try:
        database_payload, media_entries = _read_backup(path)
        if media_entries is not None: media_stage = _stage_media_restore(path, media_entries)
    except (ValueError, OSError, zipfile.BadZipFile, UnicodeDecodeError):
        messages.error(request, "That backup file is invalid or contains unsafe media paths.")
        return redirect("backup_center")
    fixture_path = path
    temporary_fixture = None
    old_media_root = None
    media_swapped = False
    if path.suffix.lower() == ".zip":
        temporary_fixture = _backup_dir() / f".restore-{uuid.uuid4().hex}.json"
        temporary_fixture.write_bytes(database_payload)
        fixture_path = temporary_fixture
    try:
        _create_backup(request.user)
        # Keep the pre-restore ZIP outside the transaction so it survives a failed restore.
        with transaction.atomic():
            call_command("flush", interactive=False)
            call_command("loaddata", str(fixture_path), verbosity=0)
            if media_stage is not None:
                old_media_root = _swap_media_root(media_stage)
                media_swapped = True
                media_stage = None
    except Exception:
        if media_swapped: _rollback_media_swap(old_media_root)
        messages.error(request, "Restore failed. The pre-restore backup is available for recovery.")
        return redirect("backup_center")
    finally:
        if temporary_fixture: temporary_fixture.unlink(missing_ok=True)
        if media_stage is not None: shutil.rmtree(media_stage, ignore_errors=True)
    if old_media_root: shutil.rmtree(old_media_root, ignore_errors=True)
    _sync_backup_records()
    AuditLog.objects.create(actor=None, action="database_restored", object_type="BackupRecord", object_id=str(record.pk), detail={"initiated_by":request.user.username})
    message = "Database and uploaded media restored." if path.suffix.lower() == ".zip" else "Database restored from a legacy JSON backup; uploaded media was left unchanged."
    messages.success(request, f"{message} Sign in again if your session ended.")
    return redirect("login")
