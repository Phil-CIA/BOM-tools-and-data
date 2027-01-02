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
  Check electrical specifications, package and pinout, then weigh price, SKU
  consolidation, availability, popularity and US-based manufacturer. US-based
  manufacturers are a preference, not a claim about where a component was
  manufactured. See [AGENTS.md](AGENTS.md) for the full selection, vetting and
  migration procedure.

Start with a small sample from both distributors, marked "Needs review".
The upstream importer writes directly to the database, so back up first.
Supplier metadata lookup is separate from importing an order history.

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

## References

- [Docker installation](https://docs.part-db.de/installation/installation_docker.html)
- [Import and export fields](https://docs.part-db.de/usage/import_export.html)
- [Part-DB documentation](https://docs.part-db.de/)
