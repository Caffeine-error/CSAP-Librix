from django.contrib import messages
from django.db.models import Q
from django.shortcuts import redirect, render
from django.core import signing
from django.urls import reverse
from django.views.decorators.http import require_POST
from uuid import uuid4
from .services import send_verification_email
from .models import Course, User
def register(request):
    if request.method == "POST":
        data = request.POST
        if data.get("password") != data.get("confirm_password"):
            messages.error(request, "Those passwords do not match.")
        elif data.get("sms_notifications") and not data.get("contact_number", "").strip():
            messages.error(request, "Add a contact number to receive text notifications.")
        elif not data.get("course"):
            messages.error(request, "Please choose your course.")
        elif User.objects.filter(Q(student_id=data.get("student_id", "").strip()) | Q(email__iexact=data.get("email", "").strip())).exists():
            messages.error(request, "That student ID or email is already registered.")
        else:
            user = User(username=data.get("student_id", "").strip(), student_id=data.get("student_id", "").strip(), first_name=data.get("first_name", "").strip(), last_name=data.get("last_name", "").strip(), middle_name=data.get("middle_name", "").strip(), email=data.get("email", "").strip(), contact_number=data.get("contact_number", "").strip(), role=User.Role.STUDENT, year_level=data.get("year_level") or None, course_id=data.get("course") or None, email_verified=False, email_notifications=data.get("email_notifications") == "on", sms_notifications=data.get("sms_notifications") == "on")
            user.set_password(data.get("password", ""))
            try:
                user.full_clean(); user.save()
                sent = send_verification_email(request, user)
                if sent: messages.success(request, "Registration received. Verify your email, then wait for library staff to review your account.")
                else: messages.warning(request, "Registration was saved, but the verification email could not be sent. Contact the library to verify your address.")
                return redirect("login")
            except Exception as exc:
                errors = sum(exc.message_dict.values(), []) if hasattr(exc, "message_dict") else []
                messages.error(request, "; ".join(errors) if errors else "Please check the registration details.")
    return render(request, "accounts/register.html", {"courses": Course.objects.filter(active=True).order_by("name")})

def verify_email(request, user_id, token):
    user = User.objects.filter(pk=user_id, is_active=True).first()
    try:
        payload = signing.loads(token, salt="librix-email-verification", max_age=86400)
        valid = user is not None and payload == {"uid": user.pk, "email": user.email, "nonce": str(user.email_verification_nonce)}
    except signing.BadSignature:
        valid = False
    if not valid:
        messages.error(request, "That verification link is invalid or expired. Please sign in to request a new one.")
        return redirect("login")
    if not user.email_verified:
        user.email_verified = True
        user.email_verification_nonce = uuid4()
        user.save(update_fields=["email_verified", "email_verification_nonce"])
    messages.success(request, "Email verified. You can sign in and use your library account after staff approval.")
    return redirect("login")

@require_POST
def resend_verification(request):
    user = request.user
    if not user.is_authenticated:
        return redirect("login")
    if user.email_verified:
        messages.info(request, "Your email is already verified.")
    elif send_verification_email(request, user):
        messages.success(request, "A new verification link has been sent.")
    else:
        messages.error(request, "We could not send the verification email. Please contact the library.")
    return redirect("dashboard")
