# Eshraka ERP

Eshraka Furniture's own system for the showroom, factory, projects, stock, purchasing and finance.
Arabic first (right to left), English available. Built from scratch on Python, Django and PostgreSQL.

> **نظام إشراقة** — نظام خاص بشركة إشراقة للأثاث يربط المعرض والمصنع والمشروعات والمخازن والمشتريات والحسابات.
> الواجهة بالعربية أولًا مع إمكانية التحويل للإنجليزية. يوجد نظامان منفصلان: **تجريبي** للتدريب والتجربة، و**حقيقي** للعمل اليومي.

## How it is built

```
core/        users, the 9 roles, Eshraka Settings, cost centres, warehouses, units, item groups, audit log
ledger/      chart of accounts, journal entries, accounting months (the ONLY module that writes entries)
materials/   materials list (item cards) and the Excel import, which works on Test only
posting/     finance posting layer: turns business events into balanced journal entries
  rules/     one file per business area: purchasing, stock, manufacturing, sales, projects, subcontracting
locale/ar/   Arabic translations
docker/      start-up and daily backup scripts
```

Rules that protect the money (all covered by automatic tests):

- Every journal entry must balance; zero, one-line and group-account entries are refused.
- Posted entries and their lines can never be changed or deleted, only reversed (once).
- Nothing can be posted into a locked month, and a month with drafts cannot be locked.
- The person who creates a manual entry cannot post it; a second person must.
- The same business event is never posted twice.
- Every change to settings, lists, accounts and entries is written to a permanent audit log.

### Finance posting layer

Business modules never write accounting lines. They publish an event:

```python
from posting.events import BusinessEvent
from posting.service import publish

publish(BusinessEvent("stock.issued_to_production", date=day, key="WO-15/issue-1",
                      amounts={"cost": Decimal("12100")}))
```

`posting/rules/stock.py` turns it into *Dr Work in progress / Cr Raw materials*. Which account each movement uses
is set by the accountant on the **Account mappings** screen, so changing an account needs no code change.
To add a new kind of movement, add one `@rule` function in the right rules file plus a test.

## Test and Live systems

`docker-compose.yml` runs both on one computer, each with its own database:

| System | Address | Data |
| --- | --- | --- |
| Live | http://localhost:8000 | real company data; green **PRODUCTION** strip at the top |
| Test | http://localhost:8001 | training and trying changes; orange **TEST** strip at the top |

A daily backup of both databases is written to `./backups` and kept for 30 days. Copy that folder to an
external drive or cloud folder too.

First start:

```bash
cp .env.example .env        # then change the passwords and secret keys inside
docker compose up -d --build
docker compose exec web-live python manage.py createsuperuser
docker compose exec web-test python manage.py createsuperuser
```

Each start runs the database updates and `setup_eshraka`, which creates the 9 roles, the settings,
starting lists, the chart of accounts and the account mappings (it never overwrites existing data).

Changes reach Live only after they pass in Test: update the code, `docker compose up -d --build web-test`,
check, then `docker compose up -d --build web-live` after a backup.

## Automatic updates on Windows

One-time setup:

1. If you started Eshraka from a downloaded ZIP before, open PowerShell in that old folder and run
   `docker compose down`, and keep a copy of its `.env` file.
2. Install **Git for Windows** from git-scm.com (keep all the default choices), or use GitHub Desktop to clone instead of step 3.
3. Open PowerShell and run:
   ```powershell
   cd $HOME\Documents
   git clone https://github.com/yusufnabegh/Eshraka.git
   ```
4. Copy your `.env` file into the new `Documents\Eshraka` folder, then double-click `update-eshraka.bat` there once.
5. Double-click `turn-on-automatic-updates.bat`.

From then on Windows checks GitHub every hour while you are logged in. When there is a new version it first
backs up the Live database into `backups\`, then installs the new version and restarts. Each check is written to
`update.log`. Double-click `update-eshraka.bat` to update straight away, or `turn-off-automatic-updates.bat` to stop.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python manage.py migrate
.venv/bin/python manage.py setup_eshraka
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py runserver        # Test system on SQLite at http://127.0.0.1:8000
.venv/bin/python manage.py test             # automatic tests
```

Without `DATABASE_URL` a local SQLite file is used. Set `DATABASE_URL=postgres://...` to use PostgreSQL.
After editing `locale/ar/LC_MESSAGES/django.po`, run `python scripts/compile_translations.py`.

## Roles

Owner / General Manager · Accountant · Purchasing officer · Storekeeper · Factory manager · Workshop supervisor ·
Sales / Showroom · Project manager / Designer · System administrator. Defined in `core/roles.py`; run
`python manage.py setup_roles` after changing them. Storekeepers and workshop supervisors never see costs.
