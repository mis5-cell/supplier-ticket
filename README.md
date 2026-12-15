# Supplier tickets

Every supplier issue is logged with an owner and a target close date, and closed with a root cause, action and date.

## Run locally
    python -m venv .venv
    .venv\Scripts\pip install -r requirements.txt
    .venv\Scripts\python app.py
Open http://127.0.0.1:5000, sign in as `admin` / `admin123` (set `ADMIN_PASSWORD` to change it before first run).

## Deploy free on Render
1. Create a free Postgres database at neon.tech and copy its connection string.
2. Push this folder to a new GitHub repo.
3. On Render: New > Blueprint > pick the repo. Set `DATABASE_URL` (Neon string), `ADMIN_PASSWORD`, and for email `MAIL_SERVER`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_FROM`, `MANAGER_EMAIL`.
4. Reminders: at cron-job.org create a job that opens
   `https://<your-app>.onrender.com/cron/reminders?key=<CRON_KEY from Render>` every day at 9:00.
   It also wakes the free service. Emails are sent once per day.
5. Sign in as `admin`, add suppliers and users (with emails), then log tickets.

Free Render services sleep when idle (first load takes about a minute). Moving to a paid plan needs no code change.
