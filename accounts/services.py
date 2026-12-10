from django.conf import settings
from django.core import signing
from django.core.mail import send_mail
from django.urls import reverse


def send_verification_email(request, user):
    token = signing.dumps(
        {"uid": user.pk, "email": user.email, "nonce": str(user.email_verification_nonce)},
        salt="librix-email-verification",
    )
    url = request.build_absolute_uri(reverse("verify_email", args=[user.pk, token]))
    try:
        return send_mail(
            "Verify your CSAP Librix email",
            f"Hello {user.first_name or user.username},\n\nVerify your email within 24 hours: {url}\n\nIf you did not create this account, you can ignore this message.",
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
            fail_silently=False,
        ) == 1
    except Exception:
        return False
