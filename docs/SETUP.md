# Setup

## 1. Website, server and database
The website is the Vercel project `medical-assessment-system` (Root Directory `frontend`). The server and its Postgres database are described in `render.yaml` and created as a Render Blueprint, which fills in `DATABASE_URL` and generates `SETUP_CODE`.

**The free Render database expires 30 days after creation**, and Render deletes it 14 days later unless it is upgraded. Before then, upgrade it, or move to a free Neon database (Vercel, Storage): back up as described below, restore into Neon, and replace `DATABASE_URL`, in `render.yaml` as well.

## 2. Google Drive access
1. In Google Cloud Console, create a project and enable the **Google Drive API**.
2. Under IAM and admin, create a **service account**. It needs no roles.
3. In its Keys tab, add a JSON key. A file downloads. Treat it like a password.
4. Share the Drive folder with the service account's email address as **Viewer**.

## 3. Server settings (Render, medical-assessment-api, Environment)
Add `GOOGLE_SERVICE_ACCOUNT_JSON` with the whole key file as its value. Copy the generated `SETUP_CODE` from the same page; you need it once, in step 4.

## 4. First sign-in
Open the site. Enter the setup code and create your administrator account. This works once.

## Updating
Vercel deploys every push to `main`. Render does too once you connect GitHub in its service settings; until then use Manual Deploy there. Database changes live in `backend/alembic` and run on deploy. Roll back a bad deploy from the Render or Vercel dashboard.

## Backups
The free database has no automatic backups you should rely on. To keep a copy, allow your IP address in the database's access settings, then run `pg_dump "$DATABASE_URL" -Fc -f backup.dump` regularly and keep it private: it contains the question bank and results. Restore into an empty database with `pg_restore -d "$DATABASE_URL" backup.dump`.

## Free plan limits
The Render server sleeps when idle, so the first visit takes about a minute, and file reading pauses until someone opens the site. Exam time still counts while it sleeps. Free database storage is limited; images use most of it.
