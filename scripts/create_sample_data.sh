#!/usr/bin/env bash
# Creates a small, known BigQuery setup in the dev project so ProjectTour has something to tour.
#
# DEV-ONLY: this script WRITES to BigQuery using YOUR login. The agent itself never runs it
# and never writes anything (see CLAUDE.md). Safe to re-run: tables use CREATE OR REPLACE,
# datasets and the scheduled query are skipped if they already exist.
#
# Source: bigquery-public-data.thelook_ecommerce (free public demo store data, US region).
# Expected lineage ("answer key"):
#   raw.users + raw.orders              -> analytics.customer_orders     (query job)
#   raw.order_items + raw.products      -> analytics.daily_sales         (scheduled query)
#   raw.order_items + raw.products      -> analytics.product_performance (query job)
#   analytics.customer_orders           -> analytics.v_top_customers     (view)
#   raw.legacy_orders_2019              -> nothing (stale, unused)
#
# Usage: bash scripts/create_sample_data.sh

set -euo pipefail   # stop on the first error, undefined variable, or failed pipe

if [[ -f "$(dirname "$0")/../.env" ]]; then set -a; . "$(dirname "$0")/../.env"; set +a; fi
PROJECT="${TARGET_PROJECT_ID:?set TARGET_PROJECT_ID in .env}"
LOCATION="US"       # must match the public dataset's location
SRC="bigquery-public-data.thelook_ecommerce"

run_sql() {  # $1 = short description, $2 = SQL
  echo "  - $1"
  bq query --project_id="$PROJECT" --location="$LOCATION" --use_legacy_sql=false --quiet "$2" >/dev/null
}

make_dataset() {  # $1 = name, $2 = description
  if bq show --project_id="$PROJECT" "$PROJECT:$1" >/dev/null 2>&1; then
    echo "  - dataset $1 exists, skipping"
  else
    bq mk --project_id="$PROJECT" --location="$LOCATION" --description="$2" \
      --label=env:dev --label=owner:projecttour "$PROJECT:$1" >/dev/null
    echo "  - created dataset $1"
  fi
}

echo "1/4 Datasets"
make_dataset raw       "Raw copies of source data (sample from thelook_ecommerce)"
make_dataset analytics "Reporting tables built from raw"

echo "2/4 Raw tables (small slice: first 5000 users and their orders)"
run_sql "raw.users" "
CREATE OR REPLACE TABLE \`$PROJECT.raw.users\`
OPTIONS (description = 'Customers (no names or emails copied)') AS
SELECT id, age, gender, country, state, city, traffic_source, created_at
FROM \`$SRC.users\` WHERE id <= 5000"

run_sql "raw.orders" "
CREATE OR REPLACE TABLE \`$PROJECT.raw.orders\`
OPTIONS (description = 'Orders placed by customers') AS
SELECT order_id, user_id, status, created_at, shipped_at, delivered_at, returned_at, num_of_item
FROM \`$SRC.orders\` WHERE user_id <= 5000"

run_sql "raw.order_items" "
CREATE OR REPLACE TABLE \`$PROJECT.raw.order_items\`
OPTIONS (description = 'One row per item in an order') AS
SELECT id, order_id, user_id, product_id, status, sale_price, created_at
FROM \`$SRC.order_items\` WHERE user_id <= 5000"

run_sql "raw.products" "
CREATE OR REPLACE TABLE \`$PROJECT.raw.products\`
OPTIONS (description = 'Product catalog') AS
SELECT id, name, brand, category, department, cost, retail_price
FROM \`$SRC.products\`"

run_sql "raw.legacy_orders_2019 (stale, unused on purpose)" "
CREATE OR REPLACE TABLE \`$PROJECT.raw.legacy_orders_2019\`
OPTIONS (description = 'Old export kept for reference') AS
SELECT order_id, user_id, status, created_at
FROM \`$SRC.orders\` WHERE user_id <= 500 AND EXTRACT(YEAR FROM created_at) = 2019"

echo "3/4 Analytics tables and view"
run_sql "analytics.customer_orders" "
CREATE OR REPLACE TABLE \`$PROJECT.analytics.customer_orders\`
OPTIONS (description = 'Order totals per customer') AS
SELECT u.id AS user_id, u.country, u.traffic_source,
       COUNT(o.order_id) AS order_count,
       COUNTIF(o.status = 'Returned') AS returned_count,
       MIN(o.created_at) AS first_order_at, MAX(o.created_at) AS last_order_at
FROM \`$PROJECT.raw.users\` u
LEFT JOIN \`$PROJECT.raw.orders\` o ON o.user_id = u.id
GROUP BY 1, 2, 3"

run_sql "analytics.product_performance" "
CREATE OR REPLACE TABLE \`$PROJECT.analytics.product_performance\`
OPTIONS (description = 'Units, revenue and margin per product') AS
SELECT p.id AS product_id, p.name, p.brand, p.category,
       COUNT(oi.id) AS units_sold,
       ROUND(SUM(oi.sale_price), 2) AS revenue,
       ROUND(SUM(oi.sale_price - p.cost), 2) AS margin
FROM \`$PROJECT.raw.products\` p
JOIN \`$PROJECT.raw.order_items\` oi ON oi.product_id = p.id
WHERE oi.status NOT IN ('Cancelled', 'Returned')
GROUP BY 1, 2, 3, 4"

run_sql "analytics.v_top_customers (view)" "
CREATE OR REPLACE VIEW \`$PROJECT.analytics.v_top_customers\`
OPTIONS (description = 'Top 100 customers by order count') AS
SELECT user_id, country, order_count
FROM \`$PROJECT.analytics.customer_orders\`
ORDER BY order_count DESC LIMIT 100"

echo "4/4 Scheduled query: analytics.daily_sales"
# Scheduled queries run as a SERVICE ACCOUNT, not a person: no browser consent needed,
# and the job keeps working if the person who created it leaves. Least privilege:
# run jobs in the project, read raw, write analytics.
SA="sample-scheduler@$PROJECT.iam.gserviceaccount.com"
if ! gcloud iam service-accounts describe "$SA" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud iam service-accounts create sample-scheduler --project "$PROJECT" \
    --display-name="Sample data scheduled query runner (dev only)"
fi
gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$SA" \
  --role=roles/bigquery.jobUser --condition=None --format=none
grant_dataset() {  # $1 = dataset, $2 = READER|WRITER  (adds SA to the dataset's access list)
  local tmp; tmp=$(mktemp)
  bq show --format=prettyjson "$PROJECT:$1" > "$tmp"
  python3 -c 'import json,sys
f,sa,role=sys.argv[1:4]; d=json.load(open(f))
if not any(a.get("userByEmail")==sa for a in d["access"]): d["access"].append({"role":role,"userByEmail":sa})
json.dump({"access":d["access"]},open(f,"w"))' "$tmp" "$SA" "$2"
  bq update --source "$tmp" "$PROJECT:$1" >/dev/null && rm -f "$tmp"
  echo "  - $SA: $2 on $1"
}
grant_dataset raw READER
grant_dataset analytics WRITER
DAILY_SALES_SQL="SELECT DATE(oi.created_at) AS sale_date, p.category,
  COUNT(*) AS items_sold, ROUND(SUM(oi.sale_price), 2) AS revenue
FROM \`$PROJECT.raw.order_items\` oi
JOIN \`$PROJECT.raw.products\` p ON p.id = oi.product_id
WHERE oi.status NOT IN ('Cancelled', 'Returned')
GROUP BY 1, 2"

if bq ls --transfer_config --transfer_location="$LOCATION" --project_id="$PROJECT" 2>/dev/null \
     | grep -q "Daily sales refresh"; then
  echo "  - scheduled query exists, skipping"
else
  PARAMS=$(python3 -c 'import json,sys; print(json.dumps({"query": sys.argv[1],
    "destination_table_name_template": "daily_sales", "write_disposition": "WRITE_TRUNCATE"}))' \
    "$DAILY_SALES_SQL")
  bq mk --transfer_config --project_id="$PROJECT" --location="$LOCATION" \
    --data_source=scheduled_query --target_dataset=analytics \
    --display_name="Daily sales refresh" --schedule="every 24 hours" \
    --service_account_name="$SA" --params="$PARAMS"
  echo "  - created scheduled query 'Daily sales refresh' (first run starts shortly)"
fi

echo "Done. Datasets (daily_sales appears after the scheduled query's first run, ~1-2 min):"
bq ls --project_id="$PROJECT"
