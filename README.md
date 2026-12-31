# Eshraka ERP

Eshraka Furniture's own system for the showroom, factory, projects, stock, purchasing and finance.
Arabic first (right to left), English available. Built from scratch on Python, Django and PostgreSQL.

> **نظام إشراقة** — نظام خاص بشركة إشراقة للأثاث يربط المعرض والمصنع والمشروعات والمخازن والمشتريات والحسابات.
> الواجهة بالعربية أولًا مع إمكانية التحويل للإنجليزية. يوجد نظامان منفصلان: **تجريبي** للتدريب والتجربة، و**حقيقي** للعمل اليومي.

## How it is built

```
core/        users, the 9 roles, Eshraka Settings, cost centres, warehouses, units, item groups, audit log
ledger/      chart of accounts, journal entries, accounting months (the ONLY module that writes entries)
materials/   materials list (item cards) and the Excel import, on Test only; estimated prices stay marked and are refused on Live
posting/     finance posting layer: turns business events into balanced journal entries
  rules/     one file per business area: purchasing, stock, manufacturing, sales, projects, subcontracting
inventory/   stock documents (opening, receipts, issues, returns, offcuts, scrap, transfers, counts), stock reports
purchasing/  suppliers, purchase requests, orders, receipts, deposits, supplier invoices, payments, purchasing reports
sales/       customers (quotations, orders and invoices come in the sales phase)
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

### Documents and workflow

Every business document inherits `core/documents.py` and moves only through the steps its module registers with
`core/workflow.py` (who may do it, from which status, and whether a second person is required). Screens use
`core/document_admin.py`, reports `core/reports.py`, and the home screen list `core/home.py`. A new module adds its own
steps, reports and alerts the same way and does not change the existing ones.

- The top bar, spaces, pages and tiles come from `core/launchpad.py`. Each module lists its own in `<module>/tiles.py`; a
  person sees only the tiles their role may open. Reports appear by themselves, and a screen without a tile shows under "More".
- Job orders, projects and project stages are rows in `CostCenter`, so every cost lands on one of them.
- Only `inventory/services.py` changes stock. Stock value always equals the stock accounts (report *Stock value compared
  with the accounts*).
- `inventory/hooks.py` lets a later module ask for approval of an issue or scrap note without changing inventory.
- Suppliers, materials and customers inherit `core/numbering.py`: the system gives the number from the range of their type
  or item group (screen *Number ranges*), it never changes, and the old code stays searchable.
- Only `purchasing/services.py` buys, receives against orders, matches invoices and pays. What Eshraka owes always equals
  the supplier accounts (report *Suppliers compared with the accounts*). Prices, limits and tolerances are in Eshraka Settings.
- `core/tests/test_cycles.py` walks every cycle through the real screens, one sign-in per role, and compares all control
  accounts after every press. A new module adds its cycle there.
- `core/guards.py` lets a module lock a setup field (kind of a warehouse, unit of an item) once documents depend on it.
- `core/tests/test_translations.py` fails when a new text has no Arabic translation.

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
5. Double-click `approve-live-update.bat` once to put that first version on Live.
6. Double-click `turn-on-automatic-updates.bat`.

### Test first, Live after approval

| Step | What happens | Who |
| --- | --- | --- |
| A change is merged on GitHub | Automatic tests have already passed | Developer, Yusuf merges |
| Within the hour | `update-eshraka.bat` installs it on **Test** only (port 8001) | Automatic |
| Try it on Test | Check the change with Test data | Yusuf |
| `approve-live-update.bat` | Backs up the Live database, keeps the old version, installs the Test version on **Live** | Yusuf |
| Something wrong on Live | `restore-live-backup.bat` restores a backup and can put the previous version back | Yusuf |

Live never builds from the folder directly: it only runs a version that was approved after running on Test.
`live-versions.log` lists every approval and restore. Each check is written to `update.log`.
`turn-off-automatic-updates.bat` stops the hourly check.

### Module switches

A new module registers itself with `features.registry.register(code, name_ar, name_en)` and its admin classes
inherit `ModuleGatedAdmin` with `module_code`. It starts **on** in Test and **off** in Live, and the owner or
system administrator switches it on in *Modules > Module switches* when it is ready.

### Rules for changes

- Modules connect through documents and posting events, never through another module's tables.
- Database changes only add. A column or table is removed in a later release, once nothing uses it.
- Every change comes with tests, and all earlier tests must still pass.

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
