web: gunicorn --bind 0.0.0.0:${PORT:-8000} --workers 1 --threads 10 --timeout 60 --access-logfile - --access-logformat '%(m)s %(U)s %(s)s %(L)s' --error-logfile - app:app
executor: python -u -m toolforge_app worker --task all
monitor: python -u -m toolforge_app worker --task monitor
setup-db: python -u -m toolforge_app init-db
health-executor: python -m toolforge_app check-health executor
health-monitor: python -m toolforge_app check-health monitor
rulesmap-update: python -u -m toolforge_app.map_worker
