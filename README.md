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

Email verification and SMS notifications are not included yet. Configurable fine-grained librarian permissions are available to administrators. Deployment to a public server still requires production configuration. Book cover files live in media storage and are not part of database JSON backups; back up the media directory separately.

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

## Prototype branch with sample data

The `codex/prototype-sample-data` branch adds a demo dataset command without changing `main`. On a local development database, apply migrations and run:

```powershell
py manage.py migrate
py manage.py seed_demo_data
```

The command creates fictional books, accounts, loans, a reservation, attendance records, a notice, and an announcement. It is additive and safe to run again: after the first seed, reruns do not change the sample records or passwords. For accounts created during the first run, the command prints unique temporary passwords once; save them for that local session. The demo accounts use reserved `example.test` email addresses. Do not run this command against production data.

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

Only a Django superuser with the Administrator role can access **Backups**. Backups are JSON fixtures stored under `private_backups/`, outside the public media route. Restore requires typing `RESTORE CSAP LIBRIX`, creates a pre-restore snapshot, and replaces database records. Back up uploaded covers separately; restoring a database fixture does not restore media files.

## AI assistant

Set `OPENAI_API_KEY` in the server environment to enable the OpenAI Responses API. The key is only read server-side. Catalog matches and actual copy counts are fetched from the database before a question is sent. If no key is configured or the API is unavailable, the assistant gives a local catalog-based fallback.

## Supplied assets

- `static/images/csap-logo.png` — supplied CSAP logo.
- `static/images/csap-background.png` — supplied Carmen Building photograph.
- `static/images/default-book-cover.svg` — neutral missing-cover placeholder.
