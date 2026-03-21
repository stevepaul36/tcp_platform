#!/usr/bin/env python3
"""TCP Platform - Application Entry Point.

Works for all deployment modes:
  - Development: python run.py
  - Docker/Self-hosted: gunicorn wsgi:app
  - Render.com: gunicorn run:app (auto-detected via FLASK_ENV=render)
"""
import os
from app import create_app

app = create_app(os.getenv('FLASK_ENV', 'development'))

if __name__ == '__main__':
    port = int(os.getenv('PORT', 5000))
    sa_email = app.config.get('SUPER_ADMIN_EMAIL', '?')
    print(f"""
    ╔════════════════════════════════════════════════╗
    ║     TCP Internship Platform v12.0              ║
    ║     http://localhost:{port}                      ║
    ║                                                ║
    ║  Super Admin (from .env):                      ║
    ║    Email: {sa_email:<37s}║
    ║    Pass:  see SUPER_ADMIN_PASSWORD in .env     ║
    ║                                                ║
    ║  ⚠  Change password after first login!         ║
    ╚════════════════════════════════════════════════╝
    """)
    app.run(host='0.0.0.0', port=port, debug=True)
