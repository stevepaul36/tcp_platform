#!/bin/bash
# TCP Platform - Deployment Script
# Usage: ./scripts/deploy.sh [initial|update|ssl DOMAIN]

set -euo pipefail

ACTION="${1:-update}"

initial_setup() {
    echo "🚀 TCP Platform - Initial Deployment"
    echo "════════════════════════════════════"

    # Check prerequisites
    for cmd in docker docker-compose; do
        if ! command -v $cmd &> /dev/null; then
            echo "❌ $cmd is required but not installed."
            exit 1
        fi
    done

    # Create .env from example
    if [ ! -f .env ]; then
        cp .env.example .env
        # Generate secret key
        SECRET=$(python3 -c "import secrets; print(secrets.token_hex(32))" 2>/dev/null || openssl rand -hex 32)
        sed -i "s/change-this-to-a-random-64-char-string/$SECRET/" .env
        echo "✅ .env created. EDIT IT with your settings before continuing!"
        echo "   Required: DATABASE_URL, MAIL settings, PLATFORM_URL, ADMIN_EMAIL"
        echo ""
        echo "   Then run: ./scripts/deploy.sh initial"
        return
    fi

    # Build and start
    echo "📦 Building containers..."
    docker-compose build --no-cache

    echo "🔄 Starting services..."
    docker-compose up -d

    echo "⏳ Waiting for database..."
    sleep 10

    echo "✅ Deployment complete!"
    echo ""
    echo "🌐 Access: http://$(hostname -I | awk '{print $1}')"
    echo "👤 Admin: check .env for ADMIN_EMAIL / Password: Admin@1234"
    echo ""
    echo "⚠️  Change the admin password immediately!"
}

update_deployment() {
    echo "🔄 TCP Platform - Update Deployment"
    echo "════════════════════════════════════"

    # Backup first
    echo "📦 Creating pre-update backup..."
    bash scripts/backup.sh

    echo "📥 Pulling latest code..."
    git pull origin main 2>/dev/null || echo "Not a git repo, skipping pull"

    echo "🔨 Rebuilding containers..."
    docker-compose build

    echo "🔄 Restarting services (zero-downtime)..."
    docker-compose up -d --no-deps --build web

    echo "✅ Update complete!"
}

setup_ssl() {
    local DOMAIN="${2:-}"
    if [ -z "$DOMAIN" ]; then
        echo "Usage: ./scripts/deploy.sh ssl yourdomain.com"
        exit 1
    fi

    echo "🔐 Setting up SSL for ${DOMAIN}"

    # Update nginx config
    sed -i "s/yourdomain.com/${DOMAIN}/g" nginx.conf

    # Create certbot directories
    mkdir -p certbot/conf certbot/www

    # Get initial certificate
    docker-compose run --rm certbot certonly \
        --webroot --webroot-path=/var/www/certbot \
        --email "$(grep ADMIN_EMAIL .env | cut -d= -f2)" \
        --agree-tos --no-eff-email \
        -d "$DOMAIN" -d "www.$DOMAIN"

    # Restart nginx
    docker-compose restart nginx

    echo "✅ SSL certificate installed for ${DOMAIN}"
}

case "$ACTION" in
    initial) initial_setup ;;
    update) update_deployment ;;
    ssl) setup_ssl "$@" ;;
    *)
        echo "Usage: ./scripts/deploy.sh [initial|update|ssl DOMAIN]"
        echo ""
        echo "  initial  - First-time deployment setup"
        echo "  update   - Update existing deployment"
        echo "  ssl      - Setup SSL certificate for domain"
        ;;
esac
