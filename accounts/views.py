from django.contrib import messages
from django.db.models import Q
from django.shortcuts import redirect, render
from .models import Course, User
def register(request):
    if request.method == "POST":
        data = request.POST
        if data.get("password") != data.get("confirm_password"):
            messages.error(request, "Those passwords do not match.")
        elif not data.get("course"):
            messages.error(request, "Please choose your course.")
        elif User.objects.filter(Q(student_id=data.get("student_id", "").strip()) | Q(email__iexact=data.get("email", "").strip())).exists():
            messages.error(request, "That student ID or email is already registered.")
        else:
            user = User(username=data.get("student_id", "").strip(), student_id=data.get("student_id", "").strip(), first_name=data.get("first_name", "").strip(), last_name=data.get("last_name", "").strip(), middle_name=data.get("middle_name", "").strip(), email=data.get("email", "").strip(), contact_number=data.get("contact_number", "").strip(), role=User.Role.STUDENT, year_level=data.get("year_level") or None, course_id=data.get("course") or None)
            user.set_password(data.get("password", ""))
            try:
                user.full_clean(); user.save(); messages.success(request, "Registration received. Library staff will review your account."); return redirect("login")
            except Exception as exc:
                errors = sum(exc.message_dict.values(), []) if hasattr(exc, "message_dict") else []
                messages.error(request, "; ".join(errors) if errors else "Please check the registration details.")
    return render(request, "accounts/register.html", {"courses": Course.objects.filter(active=True).order_by("name")})
