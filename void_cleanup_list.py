"""Generate a CSV list of cross-month voided/uncollectible invoices BEFORE March 2026.

These cases were not handled by the old export logic. The list is intended for
the tax accountant to manually correct in DATEV.

Output: void_cleanup_list.csv with columns:
  - transition_date  (when the void/uncollectible happened)
  - status           (void or uncollectible)
  - invoice_number
  - customer_id
  - account_number   (from Stripe customer metadata)
  - total_eur
  - currency
  - created_date     (when the invoice was originally created/finalized)
"""
import csv
import os
from datetime import datetime, timezone
from decimal import Decimal

import dotenv
import stripe

from stripe_datev import config

dotenv.load_dotenv()
stripe.api_key = os.environ["STRIPE_API_KEY"]
stripe.api_version = "2026-03-25.dahlia"

CUTOFF = config.accounting_tz.localize(datetime(2026, 3, 1))
OUTPUT_FILE = "void_cleanup_list.csv"


def collect_status(status):
  print(f"Fetching invoices with status='{status}' via Search API...")

  results = stripe.Invoice.search(
    query=f'status:"{status}"',
    limit=100,
    expand=["data.customer"],
  ).auto_paging_iter()

  rows = []
  for inv in results:
    if status == "void":
      transition_ts = inv.status_transitions.voided_at
    else:
      transition_ts = inv.status_transitions.marked_uncollectible_at

    if transition_ts is None:
      continue

    transition_dt = datetime.fromtimestamp(transition_ts, timezone.utc).astimezone(
      config.accounting_tz)
    created_dt = datetime.fromtimestamp(inv.created, timezone.utc).astimezone(
      config.accounting_tz)

    # Only cross-month
    if created_dt.strftime("%Y-%m") == transition_dt.strftime("%Y-%m"):
      continue

    # Only before cutoff
    if transition_dt >= CUTOFF:
      continue

    cus = inv.customer
    account_number = ""
    customer_id = ""
    if cus:
      customer_id = cus.id if hasattr(cus, "id") else str(cus)
      if hasattr(cus, "metadata") and cus.metadata:
        account_number = getattr(cus.metadata, "accountNumber", "") or ""

    rows.append({
      "transition_date": transition_dt.strftime("%Y-%m-%d"),
      "status": status,
      "invoice_number": inv.number or "",
      "customer_id": customer_id,
      "account_number": account_number,
      "total_eur": format(Decimal(inv.total) / 100, ".2f"),
      "currency": (inv.currency or "").upper(),
      "created_date": created_dt.strftime("%Y-%m-%d"),
    })

  print(f"  Found {len(rows)} cross-month {status} invoices before {CUTOFF.strftime('%Y-%m-%d')}")
  return rows


def main():
  voided = collect_status("void")
  uncollectible = collect_status("uncollectible")

  all_rows = voided + uncollectible
  # Sort by transition date ascending
  all_rows.sort(key=lambda r: (r["transition_date"], r["invoice_number"]))

  fields = [
    "transition_date",
    "status",
    "invoice_number",
    "customer_id",
    "account_number",
    "total_eur",
    "currency",
    "created_date",
  ]

  with open(OUTPUT_FILE, "w", newline="", encoding="utf-8") as f:
    writer = csv.DictWriter(f, fieldnames=fields)
    writer.writeheader()
    writer.writerows(all_rows)

  total_eur = sum(Decimal(r["total_eur"]) for r in all_rows if r["currency"] == "EUR")
  print(f"\n{'='*60}")
  print(f"Wrote {len(all_rows)} rows to {OUTPUT_FILE}")
  print(f"  Voided: {len(voided)}")
  print(f"  Uncollectible: {len(uncollectible)}")
  print(f"  Total amount (EUR only): {total_eur:,.2f} EUR")
  print('='*60)


if __name__ == "__main__":
  main()
