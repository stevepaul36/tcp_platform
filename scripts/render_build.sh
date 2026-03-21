#!/usr/bin/env bash
# TCP Platform - Render Build Script
# This runs during Render's build phase.

set -o errexit

echo "📦 Installing Python dependencies..."
pip install --upgrade pip
pip install -r requirements.txt

echo "📁 Creating required directories..."
mkdir -p uploads logs backups

echo "✅ Build complete!"
