# Parts inventory

Local [Part-DB](https://github.com/Part-DB/Part-DB-server) deployment, using the
upstream application rather than a custom inventory system.

## Start on Windows

Install Docker Desktop with its WSL 2 backend, restart if required, and start
Docker Desktop. Run these PowerShell commands from this repository:

```powershell
# Run once. Do not overwrite an existing .env: keep the instance secret stable.
if (Test-Path .env) { throw '.env already exists' }
$bytes = [byte[]]::new(32)
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
$secret = [Convert]::ToHexString($bytes).ToLowerInvariant()
Set-Content -Path .env -Value "APP_SECRET=$secret" -Encoding ascii

docker compose up -d
docker compose exec --user=www-data partdb php bin/console doctrine:migrations:migrate --no-interaction
```

Open http://localhost:8080 and sign in as `admin` with the password printed by
the migration command. Change the initial password in Part-DB.

The instance is accessible only on this computer. It uses English, the
America/Chicago timezone, and USD. Choose the base currency before importing
prices; Part-DB does not support changing it later.

## Persistence and maintenance

The database, attachments, and public media use named Docker volumes
`bom-parts-database`, `bom-parts-uploads`, and `bom-parts-public-media`.
They survive container recreation and worktree removal, but are not backups.
Do not use `docker compose down --volumes`, delete these volumes, or reset
Docker Desktop without backing them up.

Keep `.env` secure and preserve it alongside backups. Keep purchase exports,
credentials, and inventory backups out of Git; `private/` and `backups/` are
ignored. Repository files alone cannot restore inventory.

Stop/start with `docker compose stop` and `docker compose up -d`.
Inspect status with `docker compose ps` and logs with `docker compose logs`.
The image is pinned to a release. Back up all three volumes with the application
stopped before upgrading, then change the image version, run
`docker compose up -d`, and run the migration command again.

On a fresh 2.22.0 SQLite installation, all upstream migrations complete, but
`doctrine:schema:validate` reports differences from the entity mappings.
Login works; this does not establish that every feature is unaffected.
Do not apply `doctrine:schema:update --force` to work around this: keep the
upstream migration-managed schema.

## Inventory workflow

- Categorize by part type; use function tags such as power regulation,
  switching, protection, sensing, and interface.
- Track manufacturer plus MPN separately from DigiKey and LCSC supplier SKUs.
  Do not merge different manufacturer parts merely because values match.
- The configured locations use `BOX-01`–`BOX-03` with seven rows of four
  compartments, and `BOX-04`–`BOX-13` with four rows of four. Locations run
  from A1 across each row; preserve the physical sequence and gaps. Keep
  locations independent of categories so moving a part does not change its
  classification.
- Use tags such as `preferred`, `approved-alternate`, and `avoid-new-designs`
  for standardization. Approval of an alternate is application-specific.
- Import purchase history only after reviewing and deduplicating it.
  Purchased quantities are not current stock: leave stock unknown until counted.
  Retain dated order lines separately for purchase-frequency analysis.
- Require agents to search existing suitable parts before proposing a new SKU.
  Check electrical specifications, package and pinout before ranking by
  preference, price and availability. US-based manufacturers are a preference,
  not a claim about where a component was manufactured.

Start with a small sample from both distributors, marked "Needs review".
The upstream importer writes directly to the database, so back up first.
Supplier metadata lookup is separate from importing an order history.

### Agent access (MCP)

Local agents read the inventory through Part-DB's MCP server at
`http://localhost:8080/mcp`; it works only while the container is running.

- In System settings, AI tab: enable MCP and leave the part-editing tools off.
- Give the user the "Use MCP tools" API permission and create a **Read-Only**
  API token. Tokens expire; create a new one when access starts failing with 401.
- Add the server to `%USERPROFILE%\.copilot\mcp-config.json` as an `http`
  server with an `Authorization: Bearer <token>` header. Never commit the token.
- Tell agents to check inventory before proposing parts, in
  `%USERPROFILE%\.copilot\copilot-instructions.md`. Stock counts for resistors
  and capacitors are on the `(generic)` bin entries, not the part numbers.

Search results, including purchase notes, are sent to the AI model.

### Prepare distributor exports

The standard-library Python helper prepares files only; it never accesses the
live database. Put a JSON array of exact export filenames in
`private/source_files.json`, then run:

```powershell
python tools\prepare_import.py --manifest private\source_files.json --source "$env:USERPROFILE\Downloads" --output private\import-batch
python -m unittest discover -s tests -v
```

Use a new output directory for each run. Outputs include preserved purchase
lines, a purchase-frequency ranking, a Part-DB catalog CSV, and a summary with
source-file hashes. Duplicate exports of the same supplier order are skipped
only when their normalized lines match; conflicting exports stop preparation.
Manufacturer plus MPN identifies a part. Only explicit TI/Texas Instruments and
ST/STMicroelectronics aliases are unified; other manufacturer labels stay
separate. Original labels remain in purchase history.

Catalog categories are provisional description-based classifications, not
verified specifications. All parts need review; stock, storage location, and
current price are deliberately omitted. Purchase counts are not consumption or
evidence of suitability. The flat catalog includes one supplier SKU per part;
all supplier SKUs are retained in notes and purchase history.

For a first import, select comma as CSV delimiter and `>` as path delimiter,
enable creation of unknown data structures, mark all parts "Needs review",
and abort on validation error. Review before importing: this is a creation
batch, not a safe repeatable synchronization. Reimporting can create duplicates.

#### Reconcile a new order before importing

After an order is placed, use its LCSC and DigiKey order exports and a fresh,
consistent SQLite backup of Part-DB. These exports must use the filename and
column formats accepted by `prepare_import.py` above; cart uploads are not
order exports. Keep the backup, manifest and outputs private:

```powershell
python tools\prepare_import.py --manifest private\order-files.json --source private\orders --output private\order-review --database private\snapshot.db
```

`reconciliation.csv` lists every order line as `existing`, `new`, or `review`,
with the reason and matching Part-DB IDs. Matches use supplier SKU and then
manufacturer plus MPN; conflicting or duplicate matches require review.
`new_parts.csv` contains only new-part candidates, not an automatic import.
Review the report and approve any import separately. No stock, locations or
database records are changed. Mouser exports are not supported; review those
lines manually. Repeat with a fresh snapshot if the inventory changes.

### Identify generic resistor and capacitor bins

Make a fill-in sheet from a database snapshot (never the live file) and an
order CSV with `Value`, `Package` and `Designator` columns:

```powershell
docker cp bom-parts-partdb-1:/var/www/html/var/db/app.db private\snapshot.db
python tools\generic_review.py --database private\snapshot.db --order <order.csv> --output private\generic-bins.csv
```

Rows marked `ORDER` share a value with an order line; check those first.
`purchased_candidates` lists parts of the same value from purchase history; it
does not identify what is in the bin. Fill the blank columns only with what you
can verify. The script does not update Part-DB.

Preview the filled sheet as a list of field changes, then add `--apply` once
you have reviewed it. Back up first, and use a short-lived API token with edit
scope that you revoke afterwards:

```powershell
python tools\generic_apply.py --database private\snapshot.db --sheet private\generic-bins.csv --preview private\preview.csv
```

`--overrides` takes a private CSV (`lot_id,package,voltage,tolerance,count,preferred,note`)
that corrects individual rows without editing the sheet. A field that changed in
Part-DB since the snapshot is skipped, not overwritten.

### Fill bin specs from purchase history

After new orders are imported, `tools/specs_from_history.py` records the
tolerance, or voltage and dielectric, on generic chip bins: the lowest rating
ever bought for that value and package, marked "From purchase history". Use it
only for bins filled from recorded orders. Mixed bins are skipped and bins
already annotated are left alone. Run it on a database snapshot, review the
preview, then rerun with `--apply` and a short-lived edit token:

```powershell
python tools\specs_from_history.py --database snapshot.db `
  --boxes BOX-01 BOX-02 --preview specs-preview.csv
```

## References

- [Docker installation](https://docs.part-db.de/installation/installation_docker.html)
- [Import and export fields](https://docs.part-db.de/usage/import_export.html)
- [Part-DB documentation](https://docs.part-db.de/)
