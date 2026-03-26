# TCP Platform — Render.com Deployment + Hostinger Domain

## Complete Step-by-Step Guide (Free Tier → Production)

---

## Overview

This guide covers deploying TCP Platform on **Render.com** (free tier to start, upgradable) with a custom domain from **Hostinger**. Total time: approximately 15-20 minutes.

**What you get on Render free tier:**
- Web service (sleeps after 15 min inactivity, 30-60s cold start)
- PostgreSQL database (256 MB, auto-expires after 97 days)
- HTTPS included (automatic SSL)
- GitHub auto-deploy on push

**What you get on Render Starter ($7/month):**
- Always-on web service (no sleep)
- Persistent disk for uploads
- Better performance

---

## Phase 1: Prepare Your Code

### Step 1: Push to GitHub

```bash
cd tcp_platform

# Initialize git if not already done
git init
git add .
git commit -m "TCP Platform v12.0 - production ready"
git branch -M main

# Create a repo on GitHub, then:
git remote add origin https://github.com/YOUR_USERNAME/tcp-platform.git
git push -u origin main
```

---

## Phase 2: Deploy on Render

### Option A: One-Click Deploy (Recommended)

Your project includes a `render.yaml` file that auto-configures everything.

1. Go to https://render.com and sign up (use GitHub login)
2. Click **New → Blueprint**
3. Connect your GitHub repository
4. Render reads `render.yaml` and creates:
   - Web service (`tcp-platform`)
   - PostgreSQL database (`tcp-database`)
5. Click **Apply** — deployment starts automatically

### Option B: Manual Setup

If you prefer manual control:

**Create PostgreSQL Database:**
1. Render Dashboard → **New → PostgreSQL**
2. Name: `tcp-database`
3. Database: `tcp_platform`
4. User: `tcp_user`
5. Plan: Free
6. Click **Create Database**
7. Copy the **Internal Database URL** (starts with `postgres://`)

**Create Web Service:**
1. Render Dashboard → **New → Web Service**
2. Connect your GitHub repo
3. Configure:

| Setting | Value |
|---|---|
| Name | tcp-platform |
| Runtime | Python |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `gunicorn run:app --bind 0.0.0.0:$PORT --workers 2 --timeout 120` |

4. Set **Environment Variables** (see Step 3 below)
5. Click **Create Web Service**

### Step 3: Set Environment Variables

In the Render dashboard, go to your web service → **Environment**.

**Required variables:**

```
FLASK_ENV=render
SECRET_KEY=<click Generate or paste a random 64-char string>
DATABASE_URL=<paste the Internal Database URL from your PostgreSQL>
PLATFORM_NAME=TCP Internship Platform
PLATFORM_URL=https://tcp-platform.onrender.com
ADMIN_EMAIL=your-admin@email.com
```

**Email variables (for notifications — add later if needed):**

```
MAIL_SERVER=smtp.gmail.com
MAIL_PORT=587
MAIL_USE_TLS=true
MAIL_USERNAME=your-gmail@gmail.com
MAIL_PASSWORD=your-app-password
MAIL_DEFAULT_SENDER=noreply@yourdomain.com
```

**Gmail App Password setup:**
1. Go to https://myaccount.google.com/apppasswords
2. Select "Mail" and "Other (custom name)" → "TCP Platform"
3. Copy the 16-character password
4. Use this as `MAIL_PASSWORD` (not your regular Gmail password)

### Step 4: Verify Deployment

After Render finishes building (2-3 minutes):

1. Visit: `https://tcp-platform.onrender.com`
2. You should see the login page
3. Log in with: `admin@tcplatform.com` / `Admin@1234` (or whatever you set as ADMIN_EMAIL)
4. **Immediately change the admin password** via Profile

Test the health endpoint:
```bash
curl https://tcp-platform.onrender.com/api/health
# Should return: {"status":"healthy","version":"12.0.0","database":"connected"}
```

---

## Phase 3: Connect Hostinger Domain

### Step 1: Get Render's Domain Info

1. Render Dashboard → your web service → **Settings → Custom Domains**
2. Click **Add Custom Domain**
3. Enter your domain: `yourdomain.com`
4. Render shows you what DNS records to add
5. Also add: `www.yourdomain.com`

### Step 2: Configure DNS in Hostinger

Log in to Hostinger → **Domains → yourdomain.com → DNS / Nameservers**

**Add these records:**

For root domain (`yourdomain.com`):
```
Type:   A
Name:   @
Value:  216.24.57.1
TTL:    300
```

For www subdomain:
```
Type:   CNAME
Name:   www
Value:  tcp-platform.onrender.com
TTL:    300
```

**Important:** If Hostinger has existing A records for `@`, delete them first.

### Step 3: Wait for DNS Propagation

- Usually takes 5-15 minutes
- Can take up to 48 hours in some cases
- Check status: https://www.whatsmydns.net/#A/yourdomain.com

### Step 4: Verify SSL

Render automatically issues a free SSL certificate once DNS propagates. Your site will be accessible at:
- `https://yourdomain.com`
- `https://www.yourdomain.com`

### Step 5: Update PLATFORM_URL

In Render → Environment Variables, update:
```
PLATFORM_URL=https://yourdomain.com
```

This ensures certificate QR codes and email links use your custom domain.

---

## Phase 4: Post-Deployment Setup

### Create Courses

1. Log in as admin
2. Go to **Admin → Courses → New Course**
3. Add YouTube/Vimeo URLs for training videos
4. Set credits and difficulty levels

### Invite Interns

Share your registration URL: `https://yourdomain.com/register`

Or create accounts manually via admin panel.

### Test the Full Flow

1. Register a test intern account
2. Watch a course (verify progress tracking)
3. Create and assign a task
4. Submit a GitHub URL
5. Review the submission (approve/reject)
6. Send a message
7. Create a support ticket
8. Request a certificate (if requirements met)
9. Download and verify the certificate PDF

---

## Ongoing Operations

### Auto-Deploy on Git Push

Render automatically redeploys when you push to `main`:
```bash
git add .
git commit -m "feature: added new course category"
git push origin main
# Render redeploys in ~2 minutes
```

### Database Backups

**Free tier:** Render provides daily automatic backups for 7 days.

**Manual backup:**
```bash
# From your local machine (requires psql installed)
pg_dump -Fc YOUR_RENDER_EXTERNAL_DB_URL > backup_$(date +%Y%m%d).dump
```

Find your External Database URL in Render → PostgreSQL → Info → External Database URL.

### Monitoring

- Render Dashboard → your service → **Logs** (real-time)
- Health check: `GET /api/health` (Render pings this automatically)
- Set up free monitoring: https://uptimerobot.com → monitor `https://yourdomain.com/api/health`

### Preventing Sleep on Free Tier

Render free tier sleeps after 15 minutes of inactivity. To prevent this:

**Option 1:** Upgrade to Starter plan ($7/month) — recommended for production

**Option 2:** Use a free cron service to ping your app every 14 minutes:
- https://cron-job.org (free)
- Set up a job that hits `https://yourdomain.com/api/health` every 14 minutes

### Upgrading to Paid Tier

When you're ready for production:

1. Render Dashboard → your web service → **Settings → Plan**
2. Upgrade to **Starter** ($7/month)
3. Also upgrade PostgreSQL if needed (**Starter:** $7/month, 1 GB)
4. Benefits: always-on, persistent disk, more RAM, no cold starts

---

## Migrating to Self-Hosted Later

When you're ready to move to a VPS (DigitalOcean, AWS, Hetzner):

1. Export your database:
   ```bash
   pg_dump -Fc RENDER_EXTERNAL_DB_URL > full_backup.dump
   ```

2. Follow the Docker deployment guide in `docs/DEPLOYMENT_GUIDE.md`

3. Import data:
   ```bash
   pg_restore -d YOUR_NEW_DB_URL --clean full_backup.dump
   ```

4. Update Hostinger DNS to point to your new server IP

5. The same codebase works — just change `FLASK_ENV=production` and add Redis

---

## Troubleshooting

**"Application failed to respond" (503)**
- Check Render logs for Python errors
- Verify DATABASE_URL is set correctly
- Make sure the database service is running

**"Internal Server Error" (500)**
- Check Render logs → look for Python traceback
- Common cause: missing environment variable

**Database connection errors**
- Ensure you're using the **Internal** Database URL (not External)
- Check if the PostgreSQL service is active in Render dashboard

**CSS/styles not loading**
- Clear browser cache (Ctrl+Shift+R)
- Check if static files are being served (Flask handles this on Render)

**Email not sending**
- Verify MAIL_USERNAME and MAIL_PASSWORD
- For Gmail: must use App Password, not regular password
- Check if "Less secure apps" is enabled or use App Passwords

**Custom domain not working**
- Verify DNS records at https://www.whatsmydns.net
- Wait up to 48 hours for full propagation
- Check Render → Custom Domains for SSL certificate status

---

## Cost Summary

| Component | Free Tier | Production (Starter) |
|---|---|---|
| Web Service | $0 (sleeps) | $7/month (always-on) |
| PostgreSQL | $0 (256 MB, 97-day limit) | $7/month (1 GB) |
| Custom Domain | $0 (SSL included) | $0 (SSL included) |
| Hostinger Domain | ~$10/year | ~$10/year |
| **Total** | **~$10/year** | **~$178/year** |
