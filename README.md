# Durham, NC Permits

A permit viewer for the City of Durham, North Carolina.

1. Gets data from the [All Building
   Permits](https://live-durhamnc.opendata.arcgis.com/datasets/DurhamNC::all-building-permits/about)
   dataset for a range of dates.
2. Filters permits by building type, activity, description/comment text, and proximity to an entered address.
3. Displays the matching permits in a table and on a map.
4. Centers the map on a selected permit and shows its details, with filters and the selected permit synced to URL query parameters for easy sharing.
5. Exposes Streamlit's experimental agent/MCP server (`enableAgentApi = true` in `.streamlit/config.toml`) so AI assistants can query and interact with the app directly.

The [Durham Open Data Portal](https://live-durhamnc.opendata.arcgis.com/) ArcGIS server has these
capabilities and more. I find this app simpler and faster for my use cases:

- What's being done to that building or lot I passed by recently?
- What's coming to town?

## Data & Caching

To avoid hitting Durham's ArcGIS server on every cold start, a scheduled GitHub Actions workflow
([prefetch-permits.yml](.github/workflows/prefetch-permits.yml)) caches yearly Parquet partitions
(`permits/YYYY.parquet`) in Tigris object storage:

- **Nightly** (`0 5 * * *` UTC): refreshes the current and previous year.
- **Weekly** (`0 6 * * 0` UTC): refreshes the trailing 4-year window (`current_year - 3` through
  `current_year`).
- **Archive**: partitions older than 3 years are left untouched after the initial backfill.

Requests identify themselves with `User-Agent: durham-permits/0.1 (https://github.com/parente/permits)`,
pause `0.25s` between paginated calls, retry transiently with exponential backoff, and refuse to
overwrite an existing partition with an empty response. In production the app reads from Tigris
(with 1-hour in-memory caching and background refresh); locally without Tigris credentials it falls
back to querying ArcGIS directly.

## Bootstrap

1. **Create a private bucket and two scoped access keys** (Read-Only + Editor) at
   [console.storage.dev](https://console.storage.dev) (endpoint: `https://t3.storage.dev`).

2. **Set the read-only key on Fly.io:**

   ```zsh
   read -rs "READER_KEY?Reader Access Key ID: "; echo
   read -rs "READER_SECRET?Reader Secret Access Key: "; echo

   fly secrets set --app durham-permits \
     AWS_ACCESS_KEY_ID="$READER_KEY" \
     AWS_SECRET_ACCESS_KEY="$READER_SECRET" \
     AWS_ENDPOINT_URL_S3="https://t3.storage.dev" \
     AWS_REGION="auto" \
     BUCKET_NAME="<bucket-name>"

   unset READER_KEY READER_SECRET
   ```

3. **Set GitHub Actions secrets** (deploy token + Tigris write key):

   ```zsh
   fly tokens create deploy --app durham-permits | gh secret set FLY_API_TOKEN

   read -rs "WRITER_KEY?Writer Access Key ID: "; echo
   read -rs "WRITER_SECRET?Writer Secret Access Key: "; echo

   print -rn -- "$WRITER_KEY" | gh secret set TIGRIS_ACCESS_KEY_ID
   print -rn -- "$WRITER_SECRET" | gh secret set TIGRIS_SECRET_ACCESS_KEY
   gh secret set TIGRIS_ENDPOINT_URL --body "https://t3.storage.dev"
   gh secret set TIGRIS_BUCKET_NAME --body "<bucket-name>"

   unset WRITER_KEY WRITER_SECRET
   ```

4. **Run the initial backfill** (2007–present):

   ```bash
   gh workflow run prefetch-permits.yml -f mode=backfill
   ```

5. **Configure a custom subdomain**

   ```bash
   cf dns records create \
     --zone parente.dev \
     --body '{"type":"CNAME","name":"durham-permits","content":"durham-permits.fly.dev","proxied":false, "comment": "CLI created for https://github.com/parente/permits"}'
   ```

6. **Add a certificate for the custom domain**

   ```bash
   fly certs add durham-permits.parente.dev -a durham-permits
   fly certs list
   fly certs show durham-permits.parente.dev
   ```
