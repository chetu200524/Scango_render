#!/usr/bin/env bash
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input

# Restore bundled media snapshot (global product images & shop QRs) for testing.
if ls media_parts/media.tar.gz.part-* >/dev/null 2>&1; then
  echo "Extracting bundled media files..."
  cat media_parts/media.tar.gz.part-* | tar -xzf -
fi

# Auto-create superuser on Render Free tier (where Shell/SSH is unavailable).
if [[ -n "$DJANGO_SUPERUSER_USERNAME" && -n "$DJANGO_SUPERUSER_PASSWORD" ]]; then
  python manage.py createsuperuser --noinput || true
fi
