from datetime import timedelta
import json
import os
import urllib.request
import uuid
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.images import get_image_dimensions
from django.db import transaction, IntegrityError
from django.db.models import Q, Count
from django.core.cache import cache
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from PIL import Image, UnidentifiedImageError
from accounts.models import User
from .models import Attendance, AttendanceToken, AuditLog, Book, BookCopy, Category, ChatExchange, Loan, Notice, QrUse, Reservation
from .services import get_library_status, policy, release_next_reservation, visible_announcements

def staff_required(user, capability=None):
    if not user.is_authenticated or user.role not in (User.Role.ADMIN, User.Role.LIBRARIAN): raise PermissionDenied
    if capability and user.role == User.Role.LIBRARIAN and not getattr(user, capability, False): raise PermissionDenied

def home(request):
    if request.user.is_authenticated: return redirect("dashboard")
    featured = Book.objects.filter(archived=False).annotate(stock=Count("copies", filter=Q(copies__status="available"))).order_by("title")[:4]
    return render(request, "home.html", {"featured": featured, "library_status":get_library_status()})

@login_required
def dashboard(request):
    role = request.user.role
    if role == User.Role.STUDENT and not request.user.email_verified:
        return render(request, "accounts/verify_email_pending.html")
    if role == User.Role.STUDENT and not request.user.approved: return render(request, "accounts/pending.html")
    today = timezone.localdate()
    if role in (User.Role.ADMIN, User.Role.LIBRARIAN):
        inside = Attendance.objects.filter(time_out__isnull=True).select_related("student")
        context = {"students": User.objects.filter(role="student", approved=True).count(), "books": Book.objects.filter(archived=False).count(), "available": BookCopy.objects.filter(status="available").count(), "borrowed": Loan.objects.filter(status="borrowed").count(), "visitors_today": Attendance.objects.filter(time_in__date=today).count(), "inside": inside.count(), "pending": Loan.objects.filter(status="requested").count(), "pending_users": User.objects.filter(role="student", approved=False).count(), "recent_loans": Loan.objects.select_related("student", "copy__book").order_by("-requested_at")[:6], "inside_list": inside[:6], "role": role}
    else:
        context = {"my_loans": Loan.objects.filter(student=request.user).select_related("copy__book").order_by("-requested_at")[:5], "visits": Attendance.objects.filter(student=request.user).order_by("-time_in")[:5], "available": BookCopy.objects.filter(status="available").count(), "role": role}
    context["notices"] = request.user.notices.filter(read=False)[:4]
    context["library_status"] = get_library_status()
    context["announcements"] = visible_announcements(request.user)
    return render(request, "dashboard.html", context)

def catalog(request):
    books = Book.objects.filter(archived=False).select_related("category").annotate(stock=Count("copies", filter=Q(copies__status="available")))
    query, category = request.GET.get("q", "").strip(), request.GET.get("category", "")
    if query: books = books.filter(Q(title__icontains=query) | Q(author__icontains=query) | Q(isbn__icontains=query))
    if category: books = books.filter(category_id=category)
    return render(request, "catalog.html", {"books": books.order_by("title"), "query": query, "categories": Category.objects.order_by("name"), "selected_category": category})

def book_detail(request, book_id):
    book = get_object_or_404(Book.objects.select_related("category").annotate(stock=Count("copies", filter=Q(copies__status="available"))), pk=book_id, archived=False)
    return render(request, "book_detail.html", {"book": book})

@login_required
def book_form(request, book_id=None):
    staff_required(request.user, "can_manage_books")
    book = get_object_or_404(Book, pk=book_id) if book_id else None
    if request.method == "POST":
        data, errors = request.POST, []
        title, author = data.get("title", "").strip(), data.get("author", "").strip()
        if not title or not author: errors.append("Title and author are required.")
        image = request.FILES.get("cover_image")
        if image:
            if image.size > 5 * 1024 * 1024: errors.append("Book covers must be 5 MB or smaller.")
            elif image.name.rsplit(".", 1)[-1].lower() not in ("jpg", "jpeg", "png", "webp"): errors.append("Upload a JPG, PNG, or WEBP image.")
            else:
                try:
                    with Image.open(image) as uploaded_image:
                        if uploaded_image.format not in ("JPEG", "PNG", "WEBP"): raise ValidationError("Unsupported image type.")
                        uploaded_image.verify()
                    image.seek(0)
                    width, height = get_image_dimensions(image)
                    if not width or not height: errors.append("This file is not a valid image.")
                    image.seek(0)
                except (ValidationError, OSError, UnidentifiedImageError, Image.DecompressionBombError): errors.append("Upload a valid JPG, PNG, or WEBP image.")
        if errors:
            for error in errors: messages.error(request, error)
        else:
            book = book or Book()
            was_created = book.pk is None
            book.title, book.author, book.isbn = title, author, data.get("isbn", "").strip()
            book.publisher, book.description = data.get("publisher", "").strip(), data.get("description", "").strip()
            book.category_id, book.publication_year = data.get("category") or None, data.get("publication_year") or None
            if image: book.cover_image = image
            book.save()
            if not book.copies.exists():
                try: number_of_copies = max(0, min(100, int(data.get("copies", "1"))))
                except ValueError: number_of_copies = 1
                BookCopy.objects.bulk_create([BookCopy(book=book, barcode=f"CSAP-{uuid.uuid4().hex[:10].upper()}") for _ in range(number_of_copies)])
            if data.get("remove_cover") == "1" and not image and book.cover_image: book.cover_image.delete(save=True)
            AuditLog.objects.create(actor=request.user, action="book_created" if was_created else "book_updated", object_type="Book", object_id=str(book.pk))
            messages.success(request, "Book record saved.")
            return redirect("book_detail", book_id=book.pk)
    return render(request, "book_form.html", {"book": book, "categories": Category.objects.order_by("name")})

@login_required
@require_POST
def request_book(request, book_id):
    if request.user.role != User.Role.STUDENT or not request.user.approved or not request.user.email_verified: raise PermissionDenied
    book = get_object_or_404(Book, pk=book_id, archived=False)
    if Loan.objects.filter(student=request.user, status__in=["requested", "borrowed"]).count() >= policy().max_active_loans:
        messages.info(request, "You already have an active request or loan. Please check with the library for your borrowing limit.")
    elif book.available_copies:
        loan = Loan.objects.create(student=request.user, book=book)
        Reservation.objects.filter(student=request.user, book=book, active=True).update(active=False)
        AuditLog.objects.create(actor=request.user, action="loan_requested", object_type="Loan", object_id=str(loan.pk))
        messages.success(request, "Request sent to the library.")
    else:
        Reservation.objects.get_or_create(student=request.user, book=book, active=True)
        messages.success(request, "This title is currently out. You are in the reservation queue.")
    return redirect("book_detail", book_id=book.pk)

@login_required
def circulation(request):
    staff_required(request.user, "can_process_circulation")
    loans = Loan.objects.select_related("student", "copy__book", "processed_by").order_by("status", "-requested_at")
    return render(request, "circulation.html", {"loans": loans})

@login_required
@require_POST
def process_loan(request, loan_id, action):
    staff_required(request.user, "can_process_circulation")
    with transaction.atomic():
        loan = get_object_or_404(Loan.objects.select_for_update().select_related("student", "copy"), pk=loan_id)
        if action == "approve" and loan.status == Loan.Status.REQUESTED:
            copy = BookCopy.objects.select_for_update().filter(book=loan.book, status=BookCopy.Status.AVAILABLE).first()
            if copy is None: messages.error(request, "No copy is available for this request.")
            else:
                loan.copy, loan.status, loan.borrowed_at, loan.due_at, loan.processed_by = copy, Loan.Status.BORROWED, timezone.now(), timezone.localdate() + timedelta(days=policy().borrowing_days), request.user
                copy.status = BookCopy.Status.BORROWED; copy.save(update_fields=["status"]); loan.save()
                Notice.objects.create(recipient=loan.student, message=f"Your request was approved. Please return by {loan.due_at:%b %d}.")
                AuditLog.objects.create(actor=request.user, action="loan_approved", object_type="Loan", object_id=str(loan.pk))
                messages.success(request, "Request approved; a 14-day due date was assigned.")
        elif action == "reject" and loan.status == Loan.Status.REQUESTED:
            loan.status, loan.processed_by = Loan.Status.REJECTED, request.user; loan.save()
            Notice.objects.create(recipient=loan.student, message="Your borrowing request was declined. Please contact the library for details.")
            AuditLog.objects.create(actor=request.user, action="loan_rejected", object_type="Loan", object_id=str(loan.pk))
        elif action == "return" and loan.status == Loan.Status.BORROWED:
            loan.status, loan.returned_at, loan.processed_by = Loan.Status.RETURNED, timezone.now(), request.user
            loan.save()
            release_next_reservation(loan.book, loan.copy)
            Notice.objects.create(recipient=loan.student, message=f"{loan.copy.book.title} has been marked returned. Thank you.")
            AuditLog.objects.create(actor=request.user, action="loan_returned", object_type="Loan", object_id=str(loan.pk))
        else: messages.info(request, "That circulation action is no longer available.")
    return redirect("circulation")

@login_required
def attendance(request):
    if request.user.role == User.Role.STUDENT:
        if not request.user.approved or not request.user.email_verified: raise PermissionDenied
        history = Attendance.objects.filter(student=request.user).order_by("-time_in")[:30]
    else:
        staff_required(request.user, "can_scan_attendance"); history = Attendance.objects.select_related("student", "scanned_by").order_by("-time_in")[:50]
    from .qr import qr_data_url
    token, entrance = "", ""
    if request.user.role == User.Role.STUDENT:
        credential = AttendanceToken.objects.create(student=request.user, expires_at=timezone.now() + timedelta(minutes=10))
        token = signing.dumps({"uid": request.user.pk, "jti": str(credential.token_id)}, salt="student-qr")
    elif request.user.role in (User.Role.ADMIN, User.Role.LIBRARIAN):
        entrance = signing.dumps({"library": "entrance", "nonce": str(uuid.uuid4())}, salt="library-entrance")
    return render(request, "attendance.html", {"history": history, "qr_token": token, "qr_image": qr_data_url(token) if token else "", "entrance_qr": qr_data_url(entrance) if request.user.role in (User.Role.ADMIN, User.Role.LIBRARIAN) else ""})

@login_required
@require_POST
def scan_attendance(request):
    if request.user.role not in (User.Role.ADMIN, User.Role.LIBRARIAN, User.Role.STUDENT): raise PermissionDenied
    if request.user.role == User.Role.STUDENT and not request.user.email_verified: raise PermissionDenied
    staff = request.user.role in (User.Role.ADMIN, User.Role.LIBRARIAN)
    if staff: staff_required(request.user, "can_scan_attendance")
    try:
        token = request.POST.get("token", "")
        try:
            payload = signing.loads(token, salt="student-qr", max_age=600)
            kind = "student"
        except signing.BadSignature:
            payload = signing.loads(token, salt="library-entrance", max_age=600)
            kind = "entrance"
        if kind == "entrance" and request.user.role == User.Role.STUDENT:
            student = User.objects.get(pk=request.user.pk, role=User.Role.STUDENT, approved=True, is_active=True)
        elif kind == "student" and staff:
            student = User.objects.get(pk=payload["uid"], role=User.Role.STUDENT, approved=True, email_verified=True, is_active=True)
        else: raise PermissionDenied
    except (signing.BadSignature, User.DoesNotExist, KeyError, ValueError):
        messages.error(request, "That QR is invalid or expired.")
        return redirect("attendance")
    try:
        with transaction.atomic():
            if kind == "student":
                credential = AttendanceToken.objects.select_for_update().get(token_id=payload["jti"], student=student, expires_at__gt=timezone.now(), consumed_at__isnull=True)
                credential.consumed_at = timezone.now(); credential.save(update_fields=["consumed_at"])
            else:
                QrUse.objects.create(student=student, entrance_nonce=payload["nonce"])
            visit = Attendance.objects.select_for_update().filter(student=student, time_out__isnull=True).first()
            if not visit and not get_library_status()["open"]:
                messages.error(request, f"Check-in is unavailable: {get_library_status()['label'].lower()}. Please check current library hours.")
                return redirect("attendance")
            if visit: visit.time_out = timezone.now(); visit.save(update_fields=["time_out"]); status = "TIME-OUT"
            else: visit = Attendance.objects.create(student=student, method="staff_scan" if staff else "student_qr", scanned_by=request.user if staff else None); status = "TIME-IN"
            AuditLog.objects.create(actor=request.user, action="attendance_scan", object_type="Attendance", object_id=str(visit.pk), detail={"method":visit.method,"event":status})
    except (AttendanceToken.DoesNotExist, IntegrityError):
        messages.error(request, "That QR has already been used or expired. Refresh your pass and try again.")
        return redirect("attendance")
    messages.success(request, f"{status} recorded for {student.get_full_name()}.")
    return redirect("attendance")

@login_required
def my_qr(request):
    if request.user.role != User.Role.STUDENT or not request.user.approved or not request.user.email_verified: raise PermissionDenied
    from .qr import qr_data_url
    credential = AttendanceToken.objects.create(student=request.user, expires_at=timezone.now() + timedelta(minutes=10))
    token = signing.dumps({"uid": request.user.pk, "jti": str(credential.token_id)}, salt="student-qr")
    return render(request, "my_qr.html", {"qr_token": token, "qr_image": qr_data_url(token)})

@login_required
def assistant(request):
    if request.user.role != User.Role.STUDENT or not request.user.approved or not request.user.email_verified: raise PermissionDenied
    answer, question = None, ""
    history = ChatExchange.objects.filter(student=request.user).order_by("-created_at")[:8]
    if request.method == "POST":
        question = request.POST.get("question", "").strip()[:500]
        throttle_key = f"assistant:{request.user.pk}"
        count = cache.get(throttle_key, 0)
        if count >= 10: messages.error(request, "Please wait a minute before asking another question.")
        elif question:
            cache.set(throttle_key, count + 1, 60)
            search_text = question
            if request.user.course and any(term in question.lower() for term in ("recommend", "for my course", "for nursing", "for my program")):
                search_text += " " + request.user.course.name
            stop_words = {"the", "and", "for", "with", "have", "find", "show", "about", "from", "book", "books", "any", "are", "our", "does", "is", "we", "do", "you"}
            words = [word.strip(".,?!:;").lower() for word in search_text.split() if len(word.strip(".,?!:;").lower()) > 2 and word.strip(".,?!:;").lower() not in stop_words]
            terms = Q()
            for word in words: terms |= Q(title__icontains=word) | Q(author__icontains=word) | Q(category__name__icontains=word)
            records = list(Book.objects.filter(archived=False).filter(terms).select_related("category").distinct()[:6]) if words else []
            status = get_library_status()
            rules = policy()
            catalog = "\n".join(f"{b.title} — {b.author}; category: {b.category or 'Uncategorized'}; available copies: {b.available_copies}" for b in records)
            context_facts = f"Today's library status: {status['label']} ({status['detail']}). Borrowing period: {rules.borrowing_days} days; active-loan limit: {rules.max_active_loans}."
            key = os.getenv("OPENAI_API_KEY")
            if key:
                body = json.dumps({"model": os.getenv("OPENAI_MODEL", "gpt-4.1-mini"), "input": [{"role": "system", "content": "You are the CSAP Librix Library Assistant. Answer briefly and helpfully. Use only supplied catalog records for book titles, authors, and stock, and supplied schedule/policy facts for hours and circulation questions. If records do not answer a book question, say you could not find a matching title. Never infer student private information."}, {"role": "user", "content": f"Library facts: {context_facts}\nCatalog records:\n{catalog or 'No matching catalog records.'}\n\nQuestion: {question}"}] }).encode()
                req = urllib.request.Request("https://api.openai.com/v1/responses", data=body, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(req, timeout=20) as response: result = json.loads(response.read())
                    answer = " ".join(part.get("text", "") for item in result.get("output", []) for part in item.get("content", []) if part.get("type") == "output_text")
                except Exception: answer = "The assistant is temporarily unavailable. You can still search the live catalog for current titles and availability."
            elif any(term in question.lower() for term in ("hour", "open", "close", "lunch")):
                answer = f"The library is {status['label'].lower()}. {status['detail']} {status['next_change']}".strip()
            elif any(term in question.lower() for term in ("borrow", "loan", "return period", "limit")):
                answer = f"The current library borrowing period is {rules.borrowing_days} days, with up to {rules.max_active_loans} active loans per student. Check with library staff for your account's current loans."
            elif records:
                answer = "Here are matching titles from the live catalog: " + "; ".join(f"{b.title} by {b.author} ({b.available_copies} available)" for b in records) + "."
            else: answer = "I couldn't find a matching title in the current catalog. Try searching the catalog by title, author, or ISBN."
            exchange = ChatExchange.objects.create(student=request.user, question=question, answer=answer)
            history = ChatExchange.objects.filter(student=request.user).exclude(pk=exchange.pk).order_by("-created_at")[:8]
    return render(request, "assistant.html", {"history": history, "answer": answer, "question": question})
