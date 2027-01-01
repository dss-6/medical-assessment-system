# Setup

## 1. Website and database (Vercel)
The website is the Vercel project `medical-assessment-system` (Root Directory `frontend`). The database is Neon Postgres on the free plan, created from that project's Storage tab.

## 2. Google Drive access
1. In Google Cloud Console, create a project and enable the **Google Drive API**.
2. Under IAM and admin, create a **service account**. It needs no roles.
3. In its Keys tab, add a JSON key. A file downloads. Treat it like a password.
4. Share the Drive folder with the service account's email address as **Viewer**.

## 3. Server settings (Render)
These live in an environment group linked to `medical-assessment-api`. `PUBLIC_APP_URL` is set on the service itself.

| Name | Value |
|---|---|
| `DATABASE_URL` | from the Neon database in Vercel |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | the whole key file |
| `SETUP_CODE` | a long random code you choose |

Saving redeploys the server and creates the tables.

## 4. First sign-in
Open the site. Enter the setup code and create your administrator account. This works once.

## Updating
Vercel deploys every push to `main`. Render does too once you connect GitHub in its service settings; until then use Manual Deploy there. Database changes live in `backend/alembic` and run on deploy. Roll back a bad deploy from the Render or Vercel dashboard.

## Backups
Neon keeps a short restore history on the free plan. For a copy you control, run `pg_dump "$DATABASE_URL" -Fc -f backup.dump` regularly and keep it private: it contains the question bank and results. Restore into an empty database with `pg_restore -d "$DATABASE_URL" backup.dump`.

## Free plan limits
The Render server sleeps when idle, so the first visit takes about a minute, and file reading pauses until someone opens the site. Exam time still counts while it sleeps. Free database storage is limited; images use most of it.
