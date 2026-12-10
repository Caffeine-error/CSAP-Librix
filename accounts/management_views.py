from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from django.core.exceptions import ValidationError
from .models import Course, User
from library.models import AuditLog, Notice

def require_staff(user):
    if not user.is_authenticated or user.role not in (User.Role.ADMIN, User.Role.LIBRARIAN):
        raise PermissionDenied

@login_required
def members(request):
    require_staff(request.user)
    students = User.objects.filter(role=User.Role.STUDENT).select_related("course")
    query, course_id, status = request.GET.get("q", "").strip(), request.GET.get("course", ""), request.GET.get("status", "")
    if query: students = students.filter(Q(first_name__icontains=query) | Q(last_name__icontains=query) | Q(student_id__icontains=query) | Q(email__icontains=query))
    if course_id: students = students.filter(course_id=course_id)
    if status == "pending": students = students.filter(approved=False, is_active=True)
    elif status == "approved": students = students.filter(approved=True, is_active=True)
    elif status == "inactive": students = students.filter(is_active=False)
    return render(request, "members.html", {"students": students.order_by("approved", "last_name"), "courses": Course.objects.order_by("name"), "q": query, "selected_course": course_id, "status": status})

@login_required
@require_POST
def update_member(request, user_id, action):
    if request.user.role != User.Role.ADMIN: raise PermissionDenied
    student = get_object_or_404(User, pk=user_id, role=User.Role.STUDENT)
    if action == "approve":
        student.approved, student.is_active = True, True
        student.save(update_fields=["approved", "is_active"])
        Notice.objects.create(recipient=student, message="Your CSAP library account has been approved. You can now use Librix.")
        action_name = "student_approved"
        messages.success(request, f"{student.get_full_name()} is approved for library access.")
    elif action == "reject":
        student.approved, student.is_active = False, False
        student.save(update_fields=["approved", "is_active"])
        Notice.objects.create(recipient=student, message="Your library registration was not approved. Please contact the library office.")
        action_name = "student_rejected"
        messages.success(request, "Registration declined; the account was deactivated.")
    elif action == "activate":
        student.is_active = True
        student.approved = True
        student.save(update_fields=["approved", "is_active"])
        Notice.objects.create(recipient=student, message="Your CSAP library account has been reactivated.")
        action_name = "student_reactivated"
        messages.success(request, "Student account reactivated.")
    elif action == "deactivate":
        student.is_active = False
        student.save(update_fields=["is_active"])
        action_name = "student_deactivated"
        messages.success(request, "Student account deactivated.")
    else: raise PermissionDenied
    AuditLog.objects.create(actor=request.user, action=action_name, object_type="User", object_id=str(student.pk))
    return redirect("members")

@login_required
def staff_accounts(request):
    if request.user.role != User.Role.ADMIN: raise PermissionDenied
    if request.method == "POST":
        username, email = request.POST.get("username", "").strip(), request.POST.get("email", "").strip()
        password = request.POST.get("password", "")
        errors = []
        if not username or not email: errors.append("Username and email are required.")
        if User.objects.filter(username__iexact=username).exists(): errors.append("That username is already in use.")
        if User.objects.filter(email__iexact=email).exists(): errors.append("That email is already in use.")
        try: validate_password(password)
        except ValidationError as exc: errors.extend(exc.messages)
        if errors:
            for error in errors: messages.error(request, error)
        else:
            staff = User(username=username, email=email, first_name=request.POST.get("first_name", "").strip(), last_name=request.POST.get("last_name", "").strip(), role=User.Role.LIBRARIAN, approved=True, is_active=True, is_staff=False)
            staff.set_password(password)
            staff.save()
            AuditLog.objects.create(actor=request.user, action="librarian_created", object_type="User", object_id=str(staff.pk))
            messages.success(request, f"Librarian account created for {staff.get_full_name() or staff.username}.")
        return redirect("staff_accounts")
    staff = User.objects.filter(role=User.Role.LIBRARIAN).order_by("last_name", "username")
    return render(request, "staff_accounts.html", {"staff_accounts": staff})

@login_required
@require_POST
def staff_action(request, user_id, action):
    if request.user.role != User.Role.ADMIN: raise PermissionDenied
    staff = get_object_or_404(User, pk=user_id, role=User.Role.LIBRARIAN)
    permission_fields = ("can_manage_books", "can_process_circulation", "can_scan_attendance", "can_manage_inventory", "can_view_reports")
    if action == "permissions":
        for field in permission_fields: setattr(staff, field, request.POST.get(field) == "on")
        staff.save(update_fields=permission_fields)
        audit_action = "librarian_permissions_updated"
        messages.success(request, f"Permissions updated for {staff.get_full_name() or staff.username}.")
    elif action in ("deactivate", "activate"):
        staff.is_active = action == "activate"
        staff.save(update_fields=["is_active"])
        audit_action = "librarian_" + ("reactivated" if staff.is_active else "deactivated")
        messages.success(request, f"Librarian account {('reactivated' if staff.is_active else 'deactivated')}.")
    else: raise PermissionDenied
    AuditLog.objects.create(actor=request.user, action=audit_action, object_type="User", object_id=str(staff.pk))
    return redirect("staff_accounts")

@login_required
def courses(request):
    if request.user.role != User.Role.ADMIN: raise PermissionDenied
    if request.method == "POST":
        name = request.POST.get("name", "").strip()
        if not name: messages.error(request, "Enter a course name.")
        elif Course.objects.filter(name__iexact=name).exists(): messages.error(request, "That course already exists.")
        else:
            course = Course.objects.create(name=name[:160])
            AuditLog.objects.create(actor=request.user, action="course_created", object_type="Course", object_id=str(course.pk))
            messages.success(request, f"{course.name} added.")
        return redirect("courses")
    return render(request, "courses.html", {"courses": Course.objects.order_by("name")})

@login_required
@require_POST
def course_action(request, course_id, action):
    if request.user.role != User.Role.ADMIN: raise PermissionDenied
    course = get_object_or_404(Course, pk=course_id)
    if action == "toggle":
        course.active = not course.active
        course.save(update_fields=["active"])
    else: raise PermissionDenied
    AuditLog.objects.create(actor=request.user, action="course_activated" if course.active else "course_deactivated", object_type="Course", object_id=str(course.pk))
    messages.success(request, f"{course.name} is now {'available for registration' if course.active else 'hidden from new registrations'}.")
    return redirect("courses")
