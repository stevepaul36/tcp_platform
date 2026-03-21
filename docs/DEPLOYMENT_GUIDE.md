# TCP Internship Platform v12.0 — Deployment & Operations Guide

## Complete End-to-End Reference for Production Deployment, Maintenance, and Scaling

---

## Table of Contents

1. Architecture Overview
2. Prerequisites & System Requirements
3. Local Development Setup
4. Production Deployment (Step-by-Step)
5. Domain & SSL Configuration
6. Database Management & Backup Strategy
7. Update & Upgrade Procedures
8. Monitoring & Health Checks
9. Security Hardening
10. Scaling & Performance
11. Troubleshooting
12. Data Migration from WordPress
13. Customization Guide
14. API Reference
15. Appendix: Environment Variables

---

## 1. Architecture Overview

The TCP Platform is built on a modern Python stack designed for reliability and scalability.

**Technology Stack:**

- **Backend:** Python 3.12 + Flask 3.1 (lightweight, production-proven web framework)
- **Database:** PostgreSQL 16 (for production) or SQLite (for development)
- **Cache/Sessions:** Redis 7
- **Task Queue:** Celery (optional, for async operations)
- **Web Server:** Gunicorn (4 workers) behind Nginx reverse proxy
- **Containerization:** Docker + Docker Compose
- **SSL:** Let's Encrypt via Certbot (auto-renewal)
- **PDF Generation:** ReportLab (certificates)
- **QR Codes:** qrcode library (certificate verification)

**System Architecture:**

```
Internet → Nginx (SSL, static files, reverse proxy)
            → Gunicorn (4 workers, TCP app)
              → PostgreSQL (persistent data)
              → Redis (caching, sessions, rate limits)
            → Certbot (SSL auto-renewal)
            → Backup Service (daily pg_dump)
```

**Database Schema: 13 Tables**

users, courses, course_progress, tasks, submissions, contributions, messages, tickets, ticket_replies, certificates, queue_entries, notifications, activity_logs

---

## 2. Prerequisites & System Requirements

**Minimum Server Specs (50–200 interns):**

- 2 vCPU, 4 GB RAM, 40 GB SSD
- Ubuntu 22.04 or 24.04 LTS
- Docker 24+ and Docker Compose v2

**Recommended Server Specs (200–1000 interns):**

- 4 vCPU, 8 GB RAM, 100 GB SSD
- Dedicated PostgreSQL instance
- Redis cluster for high availability

**Recommended VPS Providers:**

- DigitalOcean Droplet ($24/month for 4GB)
- AWS Lightsail ($20/month for 4GB)
- Hetzner Cloud (€7.49/month for 4GB — excellent value)
- Vultr ($24/month for 4GB)

**Domain Requirements:**

- A registered domain name (e.g., intern.yourcompany.com)
- DNS A record pointing to your server's IP
- Email service for transactional emails (Gmail SMTP, SendGrid, or Mailgun)

---

## 3. Local Development Setup

```bash
# 1. Clone the repository
git clone https://github.com/your-org/tcp-platform.git
cd tcp-platform

# 2. Create virtual environment
python3.12 -m venv venv
source venv/bin/activate  # Linux/Mac
# venv\Scripts\activate   # Windows

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment
cp .env.example .env
# Edit .env — at minimum set SECRET_KEY

# 5. Run development server
python run.py
```

The application starts at http://localhost:5000 with:

- Default admin: admin@tcplatform.com / Admin@1234
- SQLite database (auto-created)
- Debug mode enabled

---

## 4. Production Deployment (Step-by-Step)

### Step 1: Provision Server

```bash
# SSH into your server
ssh root@your-server-ip

# Update system
apt update && apt upgrade -y

# Install Docker
curl -fsSL https://get.docker.com | sh
apt install -y docker-compose-plugin

# Add deploy user
adduser tcpdeploy
usermod -aG docker tcpdeploy
su - tcpdeploy
```

### Step 2: Upload Application

```bash
# Option A: Git clone (recommended)
git clone https://github.com/your-org/tcp-platform.git
cd tcp-platform

# Option B: SCP upload
scp -r ./tcp_platform tcpdeploy@your-server-ip:~/tcp-platform
```

### Step 3: Configure Environment

```bash
cp .env.example .env
nano .env
```

**Critical settings to change:**

```
SECRET_KEY=<generate: python3 -c "import secrets; print(secrets.token_hex(32))">
DATABASE_URL=postgresql://tcp_user:STRONG_PASSWORD@db:5432/tcp_platform
PLATFORM_URL=https://yourdomain.com
ADMIN_EMAIL=admin@yourdomain.com
MAIL_SERVER=smtp.gmail.com
MAIL_USERNAME=your-email@gmail.com
MAIL_PASSWORD=your-app-password
```

### Step 4: Launch

```bash
# Build and start all services
docker compose up -d --build

# Verify all containers are running
docker compose ps

# Check application logs
docker compose logs -f web
```

### Step 5: Verify

- Visit http://your-server-ip — you should see the login page
- Log in with admin@tcplatform.com / Admin@1234
- IMMEDIATELY change the admin password via Profile

---

## 5. Domain & SSL Configuration

### Step 1: DNS Setup

Add these DNS records at your domain registrar:

```
Type    Name    Value               TTL
A       @       YOUR_SERVER_IP      300
A       www     YOUR_SERVER_IP      300
```

Wait 5–15 minutes for DNS propagation.

### Step 2: Update Nginx Config

Edit nginx.conf — replace all instances of `yourdomain.com` with your actual domain.

### Step 3: Get SSL Certificate

```bash
# Create certbot directories
mkdir -p certbot/conf certbot/www

# Temporarily use HTTP-only nginx for certificate challenge
# (comment out the SSL server block in nginx.conf first)
docker compose up -d nginx

# Get certificate
docker compose run --rm certbot certonly \
    --webroot --webroot-path=/var/www/certbot \
    --email admin@yourdomain.com \
    --agree-tos --no-eff-email \
    -d yourdomain.com -d www.yourdomain.com

# Re-enable SSL in nginx.conf, then restart
docker compose restart nginx
```

### Step 4: Auto-Renewal

The certbot container in docker-compose.yml automatically renews certificates every 12 hours. No manual action needed.

To test renewal: `docker compose run --rm certbot renew --dry-run`

---

## 6. Database Management & Backup Strategy

### Automated Backups

The docker-compose.yml includes a backup service that runs daily and retains 30 days of backups.

Backups are stored in the `backups` Docker volume.

### Manual Backup

```bash
# Using the backup script
chmod +x scripts/backup.sh
./scripts/backup.sh

# Or manually via Docker
docker exec tcp_db pg_dump -U tcp_user -Fc tcp_platform > backup_$(date +%Y%m%d).dump
```

### Restore from Backup

```bash
# Restore database
docker exec -i tcp_db pg_restore -U tcp_user -d tcp_platform --clean --if-exists < backup_20240115.dump

# Or using the script
./scripts/backup.sh --restore backups/db_20240115_120000.dump
```

### Off-Site Backup (Recommended)

```bash
# Add to crontab: daily upload to S3/remote
0 3 * * * /home/tcpdeploy/tcp-platform/scripts/backup.sh && \
    aws s3 sync /home/tcpdeploy/tcp-platform/backups/ s3://your-bucket/tcp-backups/

# Or use rclone for Google Drive, Dropbox, etc.
rclone sync ./backups remote:tcp-backups/
```

### Database Migrations

When you update the application with schema changes:

```bash
# Inside the container
docker exec tcp_web flask db upgrade

# Or from host with venv activated
FLASK_APP=run.py flask db migrate -m "description of changes"
FLASK_APP=run.py flask db upgrade
```

---

## 7. Update & Upgrade Procedures

### Routine Updates (Code Changes)

```bash
# 1. Backup first (always!)
./scripts/backup.sh

# 2. Pull latest code
git pull origin main

# 3. Rebuild and restart (zero-downtime)
docker compose build web
docker compose up -d --no-deps web

# 4. Run any database migrations
docker exec tcp_web flask db upgrade

# 5. Verify
docker compose ps
curl -s http://localhost:8000/api/health
```

### Major Version Upgrades

```bash
# 1. Full backup
./scripts/backup.sh

# 2. Stop services
docker compose down

# 3. Pull new version
git pull origin main

# 4. Rebuild everything
docker compose build --no-cache

# 5. Start with migrations
docker compose up -d
docker exec tcp_web flask db upgrade

# 6. Verify all services
docker compose ps
docker compose logs -f web
```

### Rollback Procedure

```bash
# If something goes wrong:
docker compose down

# Restore database
./scripts/backup.sh --restore backups/db_LATEST.dump

# Checkout previous version
git checkout PREVIOUS_TAG

# Rebuild and start
docker compose build
docker compose up -d
```

---

## 8. Monitoring & Health Checks

### Built-in Health Check

```bash
curl http://localhost:8000/api/health
# Returns: {"status": "healthy", "version": "12.0.0"}
```

### Docker Health Monitoring

```bash
# Check container status
docker compose ps

# View logs
docker compose logs -f web      # Application logs
docker compose logs -f db       # Database logs
docker compose logs -f nginx    # Nginx access/error logs

# Resource usage
docker stats
```

### Recommended External Monitoring

- **Uptime:** UptimeRobot (free, monitors /api/health)
- **Errors:** Sentry (free tier, catches Python exceptions)
- **Metrics:** Prometheus + Grafana (self-hosted) or Datadog
- **Logs:** Loki + Grafana or Papertrail

### Adding Sentry (Error Tracking)

```bash
pip install sentry-sdk[flask]
```

Add to .env:
```
SENTRY_DSN=https://your-sentry-dsn
```

Add to app/__init__.py:
```python
import sentry_sdk
sentry_sdk.init(dsn=os.getenv('SENTRY_DSN'), traces_sample_rate=0.1)
```

---

## 9. Security Hardening

### Application Security (Already Built-in)

- CSRF protection on all forms (Flask-WTF)
- Password hashing (Werkzeug/bcrypt)
- Rate limiting (5 login attempts per 15 minutes)
- Strong password enforcement (8+ chars, mixed case, numbers)
- SQL injection prevention (SQLAlchemy parameterized queries)
- XSS prevention (Jinja2 auto-escaping)
- Session security (HTTPOnly, SameSite cookies)
- Role-based access control (admin decorator)

### Server Security

```bash
# Firewall (UFW)
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp    # SSH
ufw allow 80/tcp    # HTTP
ufw allow 443/tcp   # HTTPS
ufw enable

# SSH hardening
nano /etc/ssh/sshd_config
# Set: PermitRootLogin no
# Set: PasswordAuthentication no (use SSH keys)
systemctl restart sshd

# Automatic security updates
apt install unattended-upgrades
dpkg-reconfigure -plow unattended-upgrades
```

### Regular Security Tasks

1. **Weekly:** Review activity logs (Admin > Activity Log)
2. **Monthly:** Update Docker images (`docker compose pull && docker compose up -d`)
3. **Monthly:** Update Python dependencies (`pip install --upgrade -r requirements.txt`)
4. **Quarterly:** Review user accounts, deactivate inactive users
5. **Annually:** Rotate SECRET_KEY (invalidates all sessions)

---

## 10. Scaling & Performance

### Vertical Scaling (Quick Wins)

```yaml
# docker-compose.yml — increase Gunicorn workers
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "8", ...]
```

Rule of thumb: workers = (2 × CPU cores) + 1

### Horizontal Scaling (500+ Users)

```yaml
# Scale web containers
docker compose up -d --scale web=3

# Update nginx for load balancing
upstream tcp_app {
    least_conn;
    server web_1:8000;
    server web_2:8000;
    server web_3:8000;
}
```

### Database Optimization

```sql
-- Add indexes for common queries (run in psql)
CREATE INDEX idx_tasks_intern_status ON tasks(intern_id, status);
CREATE INDEX idx_submissions_user_status ON submissions(user_id, status);
CREATE INDEX idx_notifications_user_read ON notifications(user_id, is_read);
CREATE INDEX idx_messages_recipient_read ON messages(recipient_id, is_read);
```

### Caching Strategy

Redis caching is configured. For high-traffic deployments:

```python
# In routes, cache expensive queries:
from app import cache

@cache.cached(timeout=60, key_prefix='admin_stats')
def get_admin_stats():
    # ... expensive aggregation queries
```

### CDN for Static Files

For global deployments, serve static files via CDN:

1. Upload /app/static/ to CloudFlare R2, AWS S3, or similar
2. Configure CDN URL in templates
3. Set long cache headers (30 days for versioned assets)

---

## 11. Troubleshooting

### Common Issues

**"502 Bad Gateway"**

```bash
docker compose logs web   # Check if Gunicorn crashed
docker compose restart web
```

**"Database connection refused"**

```bash
docker compose ps db      # Check if PostgreSQL is running
docker compose restart db
sleep 10
docker compose restart web
```

**"Permission denied" on uploads**

```bash
docker exec tcp_web chown -R tcpuser:tcpuser /app/uploads
```

**"CSRF token missing"**

Clear browser cookies or ensure all forms include `{{ csrf_token() }}`.

**Email not sending**

Check MAIL_* settings in .env. For Gmail, use App Passwords (not regular password). Enable "Less secure apps" or generate an App Password at myaccount.google.com.

**Container runs out of memory**

```bash
# Check memory usage
docker stats

# Increase in docker-compose.yml:
services:
  web:
    deploy:
      resources:
        limits:
          memory: 1G
```

---

## 12. Data Migration from WordPress

If you have existing data in the WordPress TCP plugin:

### Export from WordPress

```sql
-- Run in WordPress database (phpMyAdmin or mysql CLI)
-- Export users
SELECT * FROM wp_tcp_users INTO OUTFILE '/tmp/tcp_users.csv'
FIELDS TERMINATED BY ',' ENCLOSED BY '"' LINES TERMINATED BY '\n';

-- Export courses, tasks, etc. similarly
```

### Import to TCP Platform

```python
# scripts/migrate_from_wp.py
import csv
from app import create_app
from app.models import db, User, Course, Task

app = create_app('production')

with app.app_context():
    # Import users
    with open('tcp_users.csv') as f:
        reader = csv.DictReader(f)
        for row in reader:
            user = User(
                email=row['email'],
                first_name=row['first_name'],
                last_name=row['last_name'],
                credits=int(row['credits'] or 0),
                bio=row.get('bio', ''),
                github_url=row.get('github_url', ''),
            )
            user.set_password('TempPass123!')  # Users must reset
            db.session.add(user)
    db.session.commit()
    print(f"Imported {User.query.count()} users")
```

---

## 13. Customization Guide

### Branding

- **Logo:** Replace the "T" icon in base.html with your logo
- **Colors:** Edit CSS variables in base.html (:root section)
- **Name:** Set PLATFORM_NAME in .env

### Certificate Template

Edit `app/certificates/routes.py` → `generate_certificate_pdf()` to customize:
- Colors, fonts, layout
- Company logo (add as image to static/)
- Text, formatting, QR code position

### Adding New Features

1. Create a new blueprint: `app/new_feature/__init__.py` and `routes.py`
2. Register in `app/__init__.py`
3. Add templates in `app/templates/new_feature/`
4. Add navigation links in `base.html`
5. Run database migration if new models added

### Custom Email Templates

Add templates in `app/templates/email/` and use Flask-Mail:

```python
from flask_mail import Message
from app import mail

msg = Message('Welcome!', recipients=[user.email])
msg.html = render_template('email/welcome.html', user=user)
mail.send(msg)
```

---

## 14. API Reference

### Public Endpoints

| Endpoint | Method | Description |
|---|---|---|
| /api/health | GET | Health check |
| /certificates/verify | GET/POST | Verify certificate (token param) |
| /login | GET/POST | User login |
| /register | GET/POST | User registration |

### Authenticated Endpoints (require login)

| Endpoint | Method | Description |
|---|---|---|
| /api/notifications/count | GET | Unread notification + message count |
| /api/progress | POST | Update course progress |
| /courses/<id>/progress | POST | Update specific course progress |
| /dashboard | GET | Intern dashboard |
| /courses | GET | Course library |
| /tasks | GET | Assigned tasks |
| /tasks/<id>/submit | POST | Submit work for a task |
| /contributions/new | POST | Submit new contribution |
| /messages/new | POST | Send message |
| /tickets/new | POST | Create support ticket |
| /certificates/request | POST | Request certificate |

### Admin Endpoints (require admin role)

| Endpoint | Method | Description |
|---|---|---|
| /admin | GET | Admin dashboard |
| /admin/interns | GET | Manage interns |
| /admin/courses/new | POST | Create course |
| /admin/tasks/new | POST | Create/assign task |
| /admin/submissions/<id>/review | POST | Review submission |
| /admin/contributions/<id>/review | POST | Review contribution |
| /admin/certificates/<id>/issue | POST | Issue certificate |

---

## 15. Appendix: Environment Variables

| Variable | Required | Default | Description |
|---|---|---|---|
| SECRET_KEY | Yes | dev-secret | Flask secret key (64+ chars for production) |
| DATABASE_URL | Yes | sqlite:///tcp_platform.db | PostgreSQL connection string |
| REDIS_URL | No | memory:// | Redis URL for caching |
| FLASK_ENV | No | development | Environment (development/production) |
| PLATFORM_NAME | No | TCP Internship Platform | Display name |
| PLATFORM_URL | Yes (prod) | http://localhost:5000 | Public URL (used in certificates) |
| ADMIN_EMAIL | No | admin@tcplatform.com | Default admin email |
| MAIL_SERVER | No | smtp.gmail.com | SMTP server |
| MAIL_PORT | No | 587 | SMTP port |
| MAIL_USE_TLS | No | true | Enable TLS |
| MAIL_USERNAME | No | — | SMTP username |
| MAIL_PASSWORD | No | — | SMTP password |
| MIN_CREDITS_FOR_CERT | No | 100 | Minimum credits for certificate |
| MIN_COURSES_FOR_CERT | No | 3 | Minimum courses for certificate |
| MIN_TASKS_FOR_CERT | No | 5 | Minimum tasks for certificate |
| STANDARD_QUEUE_DAYS | No | 14 | Standard queue wait time |
| PRIORITY_QUEUE_DAYS | No | 7 | Priority queue wait time |
| PRIORITY_UPGRADE_FEE | No | 10.00 | Priority queue fee (USD) |
| MAX_CONTENT_LENGTH | No | 16777216 | Max upload size (bytes) |
| BACKUP_DIR | No | backups | Backup directory path |
| BACKUP_RETENTION_DAYS | No | 30 | Days to keep backups |

---

## Quick Reference Card

```
Start Development:    python run.py
Start Production:     docker compose up -d
Stop All:             docker compose down
View Logs:            docker compose logs -f web
Backup:               ./scripts/backup.sh
Update:               ./scripts/deploy.sh update
SSL Setup:            ./scripts/deploy.sh ssl yourdomain.com
Database Shell:       docker exec -it tcp_db psql -U tcp_user tcp_platform
App Shell:            docker exec -it tcp_web flask shell
Health Check:         curl localhost:8000/api/health
```

---

**TCP Internship Platform v12.0 — Python Edition**
**Built for production. Ready to scale.**
