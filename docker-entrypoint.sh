#!/bin/sh
set -e

echo "→ Migratsiyalar qo'llanmoqda..."
if ! python manage.py migrate --noinput; then
    # Baza tuzilmasi kodga mos kelmasa, server ishga tushmaydi. Baza hali
    # ochilmagan bo'lsa, docker konteynerni o'zi qayta ishga tushiradi.
    cat >&2 <<'EOF'
✖ Migratsiya bajarilmadi, server ishga tushirilmadi. Sababi yuqoridagi xatoda.
  Baza bilan aloqa bo'lmasa: MySQL ishlayotganini va .env dagi DB_* ni tekshiring.
  Boshqa xato bo'lsa, qaysi migratsiya qolganini ko'ring:
    docker compose run --rm --entrypoint python backend manage.py showmigrations
EOF
    exit 1
fi

echo "→ Statik fayllar to'planmoqda..."
python manage.py collectstatic --noinput || echo "⚠ Statik fayllar to'planmadi, sababi yuqoridagi xatoda" >&2

echo "→ Server ishga tushmoqda..."
exec "$@"
