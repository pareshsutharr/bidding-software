# Putting GeM Bids on a server

This sets up one server with HTTPS, a database, file storage and daily backups. Follow the steps in order. It needs someone who is comfortable with a terminal.

## What you need

| | |
|---|---|
| Server | Ubuntu LTS, 2 CPUs, 4 GB memory, 60 GB disk or more. Choose a data centre in India |
| Domain name | For example `bids.yourcompany.in`, which you can point at the server |
| Docker | Installed in step 1. Compose must be version 2.24 or newer |

Use the server for this app only.

## 1. Prepare the server

Log in to the server with an SSH key, not a password. Then:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y unattended-upgrades rsync
sudo timedatectl set-timezone Asia/Kolkata
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
sudo mkdir -p /opt/gem-bids && sudo chown $USER /opt/gem-bids
```

Log out and in again. `docker compose version` should show 2.24 or newer.

In your provider's firewall, allow only these incoming ports: 22 (SSH, from your own address if you can), 80 and 443. Do this at the provider, because Docker does not follow the server's own `ufw` rules.

## 2. Point the domain at the server

Add an **A record** for your domain with the server's IPv4 address. Do not add an AAAA (IPv6) record: the app listens on IPv4 only. Wait until `ping bids.yourcompany.in` shows the right address. The certificate cannot be made before that.

## 3. Copy the app

On the computer that has this folder:

```bash
rsync -av --exclude .env --exclude node_modules --exclude .next --exclude .venv --exclude backups --exclude __pycache__ ./ YOU@bids.yourcompany.in:/opt/gem-bids/
```

Your own `.env` stays behind on purpose. The server gets its own.

## 4. Settings

On the server, create `/opt/gem-bids/.env`:

```bash
cd /opt/gem-bids
umask 077
cat > .env <<EOF
COMPOSE_FILE=compose.yaml:compose.prod.yaml
DOMAIN=bids.yourcompany.in
SECRET_KEY=$(openssl rand -hex 32)
DB_PASSWORD=$(openssl rand -hex 24)
BOOTSTRAP_COMPANY=Your Company
BOOTSTRAP_ADMIN_EMAIL=you@yourcompany.in
BOOTSTRAP_ADMIN_PASSWORD=
APIFY_TOKEN=
ANTHROPIC_API_KEY=
EOF
nano .env
```

Fill in the empty lines. The admin password needs 12 characters or more. For alerts by email, add the `SMTP_` lines and `EMAIL_FROM` from `.env.example`. Do not set `APP_URL`; it follows from `DOMAIN`.

Keep a copy of this file in a password manager. It is not part of the backups. Do not change `DB_PASSWORD` later: the database keeps the first one.

## 5. Start

```bash
docker compose up -d --build
docker compose ps
```

The first start takes some minutes. Then open `https://bids.yourcompany.in` and log in as the admin. Change your password, remove `BOOTSTRAP_ADMIN_PASSWORD` from `.env`, and add your team under Settings.

Then set up the phone code: your name at the top right, Phone code. When yours works, choose under Settings, Users who else must use one. For a server that is open to the internet, choose Everyone.

An admin login cannot approve bids or see costs. Give yourself the Manager role as well if you need to.

**If it does not start:** `docker compose logs setup` and `docker compose logs api` say why in plain words. For a certificate problem, look at `docker compose logs proxy`. The usual causes are a domain that does not point at the server yet, or port 80 closed in the firewall.

### If the only admin lost the phone and the recovery codes

```bash
docker compose exec api python -m app.bootstrap --turn-off-phone-code you@yourcompany.in
```

Log in with the password and set the phone code up again. For anyone else, an admin does this under Settings, Users.

### If demo logins block the start

This happens when you move data from a computer where you tried the demo. The demo password is public, so the app refuses to start on a server while those logins work. Turn them off, then start again:

```bash
docker compose run --rm setup python -m app.bootstrap --turn-off-demo-logins
docker compose up -d
```

Another admin login must exist first. Mock bids that were turned off stay hidden.

## 6. Backups

Make one now and look at the result:

```bash
scripts/backup.sh
```

It saves the database and every new uploaded file in `/opt/gem-bids/backups`, and checks them. Database copies are kept for 30 days (`KEEP_DAYS`). Make it daily at 2:00 with `crontab -e`:

```
0 2 * * * cd /opt/gem-bids && scripts/backup.sh >> backups/backup.log 2>&1
```

**The app watches the backups.** After each run the script tells the app how it went. Admins see a warning on every page, and get an alert, when a backup failed or when none came for 48 hours (`BACKUP_WARN_HOURS`). Settings, Backups shows the last ones. To see the warning once, let a backup fail on purpose, and then make a good one:

```bash
BACKUP_DIR=/nowhere scripts/backup.sh
scripts/backup.sh
```

If the app or its database is off at that moment, it cannot be told. It then warns when the 48 hours are over.

**A backup on the same server does not help if the server is lost.** Copy it to another place at least once a week. Fetch it from the other side, so that a break-in on the server cannot delete it:

```bash
rsync -av YOU@bids.yourcompany.in:/opt/gem-bids/backups/ ~/gem-bids-backups/
```

The copies hold your prices and company papers. Keep them on an encrypted disk.

## The database at Supabase

Optional. The database then runs at Supabase, and the app and its files stay where they are. Choose the region nearest to the computer that runs the app: every page asks the database several times. Measured from India, a page took 0.1 to 0.4 seconds with a delay like Mumbai's, and 0.6 to 2.3 seconds with the real database in Ireland.

1. In Supabase, press **New project**. Choose region **South Asia (Mumbai)** and let it generate a database password. Copy the password.
2. When the project is ready, press **Connect** and choose **Session pooler**. Copy the line that starts with `postgresql://`.
3. Put it in `.env`, with the password in place of `[YOUR-PASSWORD]`:
   ```bash
   SUPABASE_OWNER_URL=postgresql://postgres.abcdefgh:PASSWORD@aws-0-ap-south-1.pooler.supabase.com:5432/postgres
   ```
4. Run `scripts/move-to-supabase.sh`. The app is away for a few minutes. The script copies everything, compares every table, and starts the app with Supabase. If anything fails, the app starts again with the old database. To only try the copy, add `--rehearse`.
5. Run `scripts/backup.sh`, and keep it in your daily `crontab`.

What to know:

- **Supabase's free plan makes no backups**, allows 500 MB, and pauses a project that is hardly used for a week. Our backup script works as before.
- The app has its own login there, which can only use the app's own tables. They are in the schema `gem`, which Supabase's web address does not show. Leave it out of "Exposed schemas" in the Data API settings.
- The connection is encrypted, and the app checks with `certs/supabase-ca.crt` that it is talking to Supabase.
- All parts of the app together open at most 12 connections. Supabase's smallest size allows 15 for this kind of connection.
- On a server the script adds itself to `COMPOSE_FILE`. Leave `DB_PASSWORD` in `.env`.
- The old database stays on the computer as it was on the day of the move, and is not started.

**To go back:** remove `COMPOSE_FILE`'s part `:compose.supabase.yaml` and the three `SUPABASE_DB_` lines from `.env`, then run `docker compose up -d`. The app then has the data of the day of the move, without anything entered since.

**A backup from before the move** cannot be put back at Supabase directly. Go back as above, restore it there, and move again to an empty project.

## 7. Restore

```bash
scripts/restore.sh backups/db-20261228-020000.dump
```

It asks you to type RESTORE. A damaged file is noticed before anything changes. The data that was there is kept as the database `gem_bids_before_restore` until the next restore. Try a restore once before you depend on it. Make a new backup right after it.

The phone codes work only with the `SECRET_KEY` they were set up with. If you restore on a server with another one, people log in with a recovery code and set up their phone again.

**To move from your computer to the server:** run `scripts/backup.sh` on the computer, copy its `backups` folder to `/opt/gem-bids/backups` on the server, and restore the newest file there. Do steps 1 to 5 first.

## 8. Updating the app

```bash
scripts/backup.sh            # on the server, first
# copy the new version with the rsync command of step 3, then on the server:
docker compose build --pull && docker compose pull db proxy && docker compose up -d
```

Do this at least once a month even if the app has not changed, because it also brings security fixes for the parts it is built on. The app is away for about a minute. To go back, copy the old version and restore the backup.

## Once a month

| Check | How |
|---|---|
| The newest backup is from last night | Settings, Backups. The reason for a failure is in `backups/backup.log` |
| A copy exists somewhere else | Look at the other place |
| The disk has space | `df -h /` |
| People who left cannot log in, and the others have the phone code on | Settings, Users |
| Emails go out | Settings, Alerts |
| Locked logins you cannot explain | Activity Log, as an admin |

## Good to know

- Login needs HTTPS. The site works only at the address in `DOMAIN`.
- Files are kept on the server's disk. To use S3 instead, set `STORAGE_BACKEND=s3` and the `S3_` and `AWS_` lines before the first start, keep the bucket private and turn on versioning. The backup script then leaves the files to S3.
- For more safety, let only your office or VPN addresses reach ports 80 and 443 in the firewall. Port 80 must be open to everyone while the certificate is made and renewed.
