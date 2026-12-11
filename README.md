# CSAP LIBRIX

CSAP LIBRIX is a Django library management system starter for Colegio de San Antonio de Padua. It uses the supplied CSAP seal and Carmen Building photograph as separate, unmodified assets and applies a restrained maroon, cream, and gold visual theme.

## Included in this build

- Custom role-aware accounts for administrators, librarians, and students, with course selection and staff approval for student registration.
- Book catalog search, categories, cover image upload/preview, image fallback, and individual copy barcodes.
- Circulation requests, staff approval/decline, configurable due dates and borrowing limits, returns, reservation queues, and student notices.
- Signed personal student QR passes, signed library entrance QR, staff camera scanning, visit history, and paired time-in/time-out records.
- Configurable weekly hours, lunch breaks, holidays, special closures, and a live open/lunch/closed status.
- Student dashboard and an optional OpenAI-backed library assistant grounded in matching catalog records. Without an API key, the assistant returns matching live titles from the database.
- Student account approval/deactivation, announcements, notifications, correction and audit history.
- Staff reports with CSV and PDF exports, course counts, individual copy inventory, overdue notices, and stale-visit cleanup commands.
- Superuser-only database backup and restore center. A pre-restore snapshot is created before a fixture restore.
- Mobile-responsive interface using the supplied official assets.

Verified email and opt-in email/SMS notice delivery are included. Configurable fine-grained librarian permissions are available to administrators. Deployment to a public server still requires production configuration. New ZIP backups include uploaded media; older JSON backups contain database records only.

## Local setup

Requires Python 3.11+ and a MySQL 8 server for the intended deployment. For a quick local evaluation, SQLite is used by default and is not intended for production.

1. Create and activate a virtual environment, then install dependencies:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   Copy-Item .env.example .env
   ```

2. Generate the initial schema migration and apply it. This project starts with a custom user model, so do this before adding production data.

   ```powershell
   py manage.py makemigrations accounts library
   py manage.py migrate
   py manage.py seed_courses
   py manage.py createsuperuser
   py manage.py runserver
   ```

   Run the workflow checks with `py manage.py test`.

3. Sign in to `/django-admin/` with the superuser. Set the account role to Administrator or Librarian there. Use the registration page and the Student accounts page to review student registrations. Administrators should configure library hours before attendance check-ins are enabled.

4. Optional daily maintenance commands can be scheduled with the institution’s task scheduler:

   ```powershell
   py manage.py send_due_notices
   py manage.py close_stale_visits
   ```

## MySQL 8 setup

Create a database and user using your institution’s normal database administration process. In `.env`, set `DB_ENGINE=mysql` and the `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, and `DB_PORT` values. Install a supported MySQL client build for your platform, then run the migration commands above. Never commit `.env` or credentials.

For a production deployment, set a unique `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=false`, and `DJANGO_ALLOWED_HOSTS` to the deployed hostnames. Terminate HTTPS at the web server and configure static/media storage so uploaded files are served as non-executable content. Development media serving is enabled only while `DEBUG` is true.

## Book cover storage

Book images are stored in `MEDIA_ROOT/book_covers/`, separate from the official static assets. Uploads are limited to 5 MB and accepted extensions are JPG, JPEG, PNG, and WEBP. A fallback cover is shown when a cover is absent or cannot load. In production, configure a private or non-executable media origin and serve images with safe content types.

## Attendance QR use

- Students open **Attendance** and scan the staff-displayed library entrance QR with their signed-in device.
- A librarian opens **Attendance** and scans the student's personal signed QR. The camera needs HTTPS (or localhost) permission. A token-entry field is available when a camera is not available.
- Tokens contain signed identifiers, not passwords or profile fields. Personal passes are one-use, expire after 10 minutes, and must be refreshed before the next staff scan. The entrance QR is short-lived and each student can use a given entrance QR once. Attendance endpoints require authentication, an approved active student account, and configured open hours for check-in.

## Reports and backups

Library staff can export attendance, circulation, student roster, and inventory reports as CSV or PDF from **Reports**. Administrators can correct visit times only with a reason; each correction is recorded in the audit history. Due notices and prior-day visit cleanup are available as management commands.

Only a Django superuser with the Administrator role can access **Backups**. New backups are ZIP archives stored under `private_backups/`, outside the public media route, and include the database fixture plus uploaded media. Restore requires typing `RESTORE CSAP LIBRIX` and creates a pre-restore ZIP before replacing database records and media. Legacy JSON backups remain restorable but contain database records only, so restoring one leaves the current media folder unchanged.

## Email and text notifications

Student registration requires email verification before the student dashboard and library actions become available. Verification links expire after 24 hours. Local development uses Django's console email backend, which prints the link in the `runserver` terminal. For production, configure `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, TLS/SSL, and `DEFAULT_FROM_EMAIL` in the server environment.

Users can opt in to email and/or SMS notices from **Notifications**. SMS uses TextBee and requires `TEXTBEE_API_KEY` plus a registered Android phone running TextBee with SMS permission; set `TEXTBEE_DEVICE_ID` only when selecting a specific device. The phone needs to stay online. Run `py manage.py deliver_notices` on a schedule (for example, every 5 minutes) to send recent notices. Requests use TextBee idempotency keys and delivery timestamps to avoid duplicate sends on normal retries. A successful API response means TextBee queued the message, not that the handset received it. Email verification is sent immediately during registration; notice delivery runs separately.

## AI assistant

Set `OPENAI_API_KEY` in the server environment to enable the OpenAI Responses API. The key is only read server-side. Catalog matches and actual copy counts are fetched from the database before a question is sent. If no key is configured or the API is unavailable, the assistant gives a local catalog-based fallback.

## Supplied assets

- `static/images/csap-logo.png` — supplied CSAP logo.
- `static/images/csap-background.png` — supplied Carmen Building photograph.
- `static/images/default-book-cover.svg` — neutral missing-cover placeholder.
