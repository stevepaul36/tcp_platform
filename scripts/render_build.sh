#!/usr/bin/env bash
# TCP Platform — Render Build Script (Free Tier)
#
# Runs during Render's BUILD phase (not at runtime).
#
# Render Free Tier filesystem notes:
#   • The build directory IS persistent across deploys (build cache).
#   • The runtime filesystem IS ephemeral — directories created here at
#     build time survive into the running container, but are wiped on
#     the next deploy or restart.
#   • Do NOT write logs or uploads here expecting them to persist.
#     Use an external service (S3, Cloudinary) for user uploads in
#     production, and rely on Render's log tab for application logs.

set -o errexit

echo "──────────────────────────────────────────"
echo "  TCP Platform — Render Build"
echo "──────────────────────────────────────────"

echo "▶ Upgrading pip..."
pip install --upgrade pip --quiet

echo "▶ Installing Python dependencies..."
pip install -r requirements.txt --quiet

# Create directories that the app expects to exist at startup.
# These will be present in the container image but are NOT persistent
# across restarts on the free tier.
echo "▶ Creating runtime directories..."
mkdir -p uploads logs backups

echo ""
echo "✅ Build complete."
