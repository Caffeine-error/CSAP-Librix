import base64
from datetime import timedelta
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand
from django.utils import timezone

from library.models import Notice


class Command(BaseCommand):
    help = "Deliver recent library notices to users who opted in. Safe to run repeatedly."

    def handle(self, *args, **options):
        sent_email = sent_sms = skipped = failed = 0
        cutoff = timezone.now() - timedelta(days=30)
        notices = Notice.objects.filter(created_at__gte=cutoff).select_related("recipient").order_by("created_at")
        for notice in notices.iterator(chunk_size=500):
            user = notice.recipient
            if notice.email_sent_at is None and user.is_active and user.email_verified and user.email_notifications and user.email:
                try:
                    count = send_mail(
                        "CSAP Librix library notice",
                        notice.message,
                        settings.DEFAULT_FROM_EMAIL,
                        [user.email],
                        fail_silently=False,
                    )
                    if count == 1:
                        notice.email_sent_at = timezone.now()
                        sent_email += 1
                    else:
                        failed += 1
                except Exception:
                    failed += 1

            if notice.sms_sent_at is None and user.is_active and user.sms_notifications and user.contact_number:
                if not self._sms_ready():
                    skipped += 1
                else:
                    try:
                        self._send_sms(user.contact_number, notice.message)
                        notice.sms_sent_at = timezone.now()
                        sent_sms += 1
                    except Exception:
                        failed += 1
            if notice.email_sent_at or notice.sms_sent_at:
                notice.save(update_fields=["email_sent_at", "sms_sent_at"])
        self.stdout.write(self.style.SUCCESS(
            f"Notice delivery complete: email sent {sent_email}, SMS sent {sent_sms}, skipped {skipped}, failed {failed}."
        ))

    @staticmethod
    def _sms_ready():
        return bool(
            settings.SMS_PROVIDER == "twilio"
            and settings.TWILIO_ACCOUNT_SID
            and settings.TWILIO_AUTH_TOKEN
            and settings.TWILIO_FROM_NUMBER
        )

    @staticmethod
    def _send_sms(to_number, message):
        sid = settings.TWILIO_ACCOUNT_SID
        auth = base64.b64encode(f"{sid}:{settings.TWILIO_AUTH_TOKEN}".encode()).decode()
        body = urlencode({"To": to_number, "From": settings.TWILIO_FROM_NUMBER, "Body": message[:1500]}).encode()
        request = Request(
            f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
            data=body,
            headers={"Authorization": f"Basic {auth}", "Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urlopen(request, timeout=20) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError("SMS provider rejected the message")
