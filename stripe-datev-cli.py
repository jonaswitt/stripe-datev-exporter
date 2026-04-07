import asyncio
import decimal
import sys
import argparse
from datetime import datetime, timedelta, timezone
import uuid
import datedelta
import stripe
from stripe_datev import save_files
from stripe_datev.csv_combine import combine_revenue_extf_csvs
from stripe_datev.helpers.processing import chunker
import stripe_datev.invoices
import stripe_datev.creditnotes
import stripe_datev.balance_transactions
import stripe_datev.customer
import stripe_datev.payouts
import stripe_datev.output
import stripe_datev.config
import stripe_datev.transfers

import os
import os.path
import dotenv

from stripe_datev.xml import create_xml
from stripe_datev.zip import zip_compressed_pdfs
import zipfile


dotenv.load_dotenv()

if "STRIPE_API_KEY" not in os.environ:
  print("Require STRIPE_API_KEY environment variable to be set")
  sys.exit(1)

stripe.api_key = os.environ["STRIPE_API_KEY"]
stripe.api_version = "2026-03-25.dahlia"

out_dir = os.path.join(os.path.dirname(os.path.realpath(__file__)), 'out')
if stripe.api_key.startswith("sk_test"):
  out_dir = os.path.join(out_dir, "test")
if not os.path.exists(out_dir):
  os.mkdir(out_dir)


class StripeDatevCli(object):

  def run(self, argv):
    parser = argparse.ArgumentParser(
      description='Stripe utility',
    )
    parser.add_argument('command', type=str, help='Subcommand to run', choices=[
      'download',
    ])

    args = parser.parse_args(argv[1:2])
    getattr(self, args.command)(argv[2:])

  def download(self, argv):
    parser = argparse.ArgumentParser(prog="stripe-datev-cli.py download")
    parser.add_argument('year', type=int, help='year to download data for')
    parser.add_argument('month', type=int, help='month to download data for')
    parser.add_argument('customer', type=str,
                        help='customer to download data for', default=None, nargs='?')

    args = parser.parse_args(argv)

    year = int(args.year)
    month = int(args.month)
    customer = args.customer

    if customer:
      print("receive data for customer: {}".format(customer))

    if month > 0:
      fromTime = stripe_datev.config.accounting_tz.localize(
        datetime(year, month, 1, 0, 0, 0, 0))
      toTime = fromTime + datedelta.MONTH
      # toTime = fromTime + timedelta(days=2)
    else:
      fromTime = stripe_datev.config.accounting_tz.localize(
        datetime(year, 1, 1, 0, 0, 0, 0))
      toTime = fromTime + datedelta.YEAR
    print("Retrieving data between {} and {}".format(fromTime.strftime(
      "%Y-%m-%d"), (toTime - timedelta(0, 1)).strftime("%Y-%m-%d")))
    thisMonth = fromTime.astimezone(
      stripe_datev.config.accounting_tz).strftime("%Y-%m")

    out_dir_dl = os.path.join(out_dir, thisMonth)
    if os.path.exists(out_dir_dl):
      raise FileExistsError(f"Directory {out_dir_dl} already exists. Please remove it first or choose a different month/year.")
    else:
      os.makedirs(out_dir_dl)

    invoices = list(
      reversed(list(stripe_datev.invoices.listFinalizedInvoices(fromTime, toTime, customer))))
    print("Retrieved {} invoice(s), total {} EUR".format(
      len(invoices), sum([decimal.Decimal(i.total) / 100 for i in invoices])))

    revenue_items = stripe_datev.invoices.createRevenueItems(
      invoices)

    creditnotes = list(
      reversed(list(stripe_datev.creditnotes.list_creditnotes(fromTime, toTime, customer) or [])))
    print("Retrieved {} creditnote(s), total {} EUR".format(
      len(creditnotes), sum([decimal.Decimal(i.total) / 100 for i in creditnotes])))

    creditnote_revenue_items = stripe_datev.creditnotes.create_revenue_item_creditnote(
      creditnotes)

    invoice_guid_dict = {}

    for invoice in invoices:
      finalized_date = datetime.fromtimestamp(
          invoice.status_transitions.finalized_at, timezone.utc
      ).astimezone(stripe_datev.config.accounting_tz)
      creditNo = invoice.number

      invoice_guid_dict[creditNo] = {
        "guid": str(uuid.uuid4()),
        "filename": "{}_{}.pdf".format(finalized_date.strftime("%Y-%m-%d"), creditNo)
      }

    for creditnote in creditnotes:
      finalized_date = datetime.fromtimestamp(
          creditnote.created, timezone.utc
      ).astimezone(stripe_datev.config.accounting_tz)
      creditNo = creditnote["number"]

      invoice_guid_dict[creditNo] = {
        "guid": str(uuid.uuid4()),
        "filename": "{}_{}.pdf".format(finalized_date.strftime("%Y-%m-%d"), creditNo),
        "invoice_number": next(
          rev["number"] for rev in creditnote_revenue_items if rev["id"] == creditnote["id"]
        )
      }

    # Balance Transactions

    disputes = list(
      stripe_datev.balance_transactions.list_dispute_chargebacks(fromTime, toTime, customer))
    print("Retrieved {} dispute(s), total {} EUR, fees {} EUR".format(
      len(disputes), sum([decimal.Decimal(c.amount) / 100 for c in disputes]), sum([decimal.Decimal(c.fee) / 100 for c in disputes])))

    pay_refunds = list(
      stripe_datev.balance_transactions.list_payment_refunds(fromTime, toTime, customer))
    print("Retrieved {} pay_refunds(s), total {} EUR, fees {} EUR".format(
      len(pay_refunds), sum([decimal.Decimal(c.amount) / 100 for c in pay_refunds]), sum([decimal.Decimal(c.fee) / 100 for c in pay_refunds])))

    refunds = list(
      stripe_datev.balance_transactions.list_refunds(fromTime, toTime, customer))
    print("Retrieved {} refunds(s), total {} EUR, fees {} EUR".format(
      len(refunds), sum([decimal.Decimal(c.amount) / 100 for c in refunds]), sum([decimal.Decimal(c.fee) / 100 for c in refunds])))

    payments = list(
      stripe_datev.balance_transactions.list_payments(fromTime, toTime, customer))
    print("Retrieved {} payments(s), total {} EUR, fees {} EUR".format(
      len(payments), sum([decimal.Decimal(c.amount) / 100 for c in payments]), sum([decimal.Decimal(c.fee) / 100 for c in payments])))

    chargetrans = list(
      stripe_datev.balance_transactions.list_charges(fromTime, toTime, customer))
    print("Retrieved {} chargetrans(s), total {} EUR, fees {} EUR".format(
      len(chargetrans), sum([decimal.Decimal(c.amount) / 100 for c in chargetrans]), sum([decimal.Decimal(c.fee) / 100 for c in chargetrans])))

    # Write Files

    overview_dir = os.path.join(out_dir_dl, "overview")
    if not os.path.exists(overview_dir):
      os.mkdir(overview_dir)

    with open(os.path.join(overview_dir, "overview-{:04d}-{:02d}.csv".format(year, month)), "w", encoding="utf-8") as fp:
      fp.write(stripe_datev.invoices.to_csv(invoices))
      print("Wrote {} invoices      to {}".format(
        str(len(invoices)).rjust(4, " "), os.path.relpath(fp.name, os.getcwd())))

    monthly_recognition_dir = os.path.join(out_dir_dl, "monthly_recognition")
    if not os.path.exists(monthly_recognition_dir):
      os.mkdir(monthly_recognition_dir)

    with open(os.path.join(monthly_recognition_dir, "monthly_recognition-{}.csv".format(thisMonth)), "w", encoding="utf-8") as fp:
      fp.write(stripe_datev.invoices.to_recognized_month_csv2(revenue_items))
      print("Wrote {} revenue items to {}".format(
        str(len(revenue_items)).rjust(4, " "), os.path.relpath(fp.name, os.getcwd())))

    datevDir = os.path.join(out_dir_dl, 'datev')
    if not os.path.exists(datevDir):
      os.mkdir(datevDir)

    # Datev Revenue

    records = []
    for revenue_item in revenue_items:
      records += stripe_datev.invoices.createAccountingRecords(
        revenue_item)

    for creditnote_rev_item in creditnote_revenue_items:
      records += stripe_datev.creditnotes.create_creditnote_accounting_records(
        creditnote_rev_item)

    # Cross-month void/uncollectible corrections: invoices created in earlier
    # months but voided/marked uncollectible in this month.
    void_corrections = list(
      stripe_datev.invoices.list_cross_month_void_corrections(fromTime, toTime))
    print("Retrieved {} cross-month void correction(s), total {} EUR".format(
      len(void_corrections),
      sum([decimal.Decimal(i.total) / 100 for i in void_corrections])))
    for inv in void_corrections:
      records += stripe_datev.invoices.create_void_correction_records(inv)

    records_by_month = {}
    for record in records:
      rev_month = record["date"].strftime("%Y-%m")
      records_by_month[rev_month] = records_by_month.get(
        rev_month, []) + [record]

    for rev_month, records in records_by_month.items():
      if rev_month == thisMonth:
        name = "EXTF_{}_Revenue.csv".format(thisMonth)
      else:
        name = "EXTF_{}_Revenue_From_{}.csv".format(rev_month, thisMonth)
      stripe_datev.output.writeRecords(os.path.join(
        datevDir, name), records, invoice_guid_dict, bezeichung="Stripe Revenue {} from {}".format(rev_month, thisMonth))

    combine_revenue_extf_csvs(out_dir, datevDir, thisMonth)

    # Datev balance transactions

    balance_trans_records = stripe_datev.balance_transactions.create_accounting_records(
      disputes)
    balance_trans_records += stripe_datev.balance_transactions.create_accounting_records(
      pay_refunds)
    balance_trans_records += stripe_datev.balance_transactions.create_accounting_records(
      refunds)
    balance_trans_records += stripe_datev.balance_transactions.create_accounting_records(
      payments)
    balance_trans_records += stripe_datev.balance_transactions.create_accounting_records(
      chargetrans)

    balance_trans_by_month = {}
    for record in balance_trans_records:
      trans_month = record["date"].strftime("%Y-%m")
      balance_trans_by_month[trans_month] = balance_trans_by_month.get(
        trans_month, []) + [record]

    for trans_month, records in balance_trans_by_month.items():
      if trans_month == thisMonth:
        name = "EXTF_{}_Balance_Transactions.csv".format(thisMonth)
      else:
        name = "EXTF_{}_Balance_Transactions_From_{}.csv".format(
          trans_month, thisMonth)
      stripe_datev.output.writeRecords(os.path.join(
        datevDir, name), records, bezeichung="Stripe Charges/Fees {} from {}".format(trans_month, thisMonth))

    # Datev transfers

    transfers = list(stripe_datev.transfers.listTransfersRaw(fromTime, toTime))
    print("Retrieved {} transfer(s), total {} EUR".format(
      len(transfers), sum([decimal.Decimal(c.amount) / 100 for c in transfers])))

    transfer_records = stripe_datev.transfers.createAccountingRecords(
      transfers)
    stripe_datev.output.writeRecords(os.path.join(datevDir, "EXTF_{}_Transfers.csv".format(
      thisMonth)), transfer_records, bezeichung="Stripe Transfers {}".format(thisMonth))

    # Datev payouts

    payoutObjects = list(stripe_datev.payouts.listPayouts(fromTime, toTime))
    print("Retrieved {} payout(s), total {} EUR".format(
      len(payoutObjects), sum([r["amount"] for r in payoutObjects])))

    payout_records = stripe_datev.payouts.createAccountingRecords(
      payoutObjects)
    stripe_datev.output.writeRecords(os.path.join(datevDir, "EXTF_{}_Payouts.csv".format(
      thisMonth)), payout_records, bezeichung="Stripe Payouts {}".format(thisMonth))

    balance_transactions = list(stripe.BalanceTransaction.list(
      created={
        "lt": int(toTime.timestamp()),
        "gte": int(fromTime.timestamp()),
      },
      type="contribution",
    ).auto_paging_iter())
    print("Retrieved {} contribution(s), total {} EUR".format(len(balance_transactions), sum(
      [-decimal.Decimal(b["amount"]) / 100 for b in balance_transactions])))

    contribution_records = stripe_datev.payouts.createAccountingRecordsContributions(
      balance_transactions)
    stripe_datev.output.writeRecords(os.path.join(datevDir, "EXTF_{}_Contributions.csv".format(
      thisMonth)), contribution_records, bezeichung="Stripe Contributions {}".format(thisMonth))

    # PDF

    skip_pdf = os.environ.get("SKIP_PDF", "0") == "1"

    pdfDir = os.path.join(out_dir_dl, 'pdf')
    if not os.path.exists(pdfDir):
      os.mkdir(pdfDir)

    if not skip_pdf:
      asyncio.run(save_files.save_files(
        invoices, "invoice_pdf", invoice_guid_dict, pdfDir))
      asyncio.run(save_files.save_files(
        creditnotes, "pdf", invoice_guid_dict, pdfDir))

      keys = list(invoice_guid_dict.keys())
      for i, work_set in enumerate(chunker(keys, 500)):
        create_xml(pdfDir, work_set, i, invoice_guid_dict, year, month)
        zip_compressed_pdfs(os.path.join(out_dir_dl, f"{thisMonth}_XML_compr_{i}.zip"),
                            pdfDir, i, work_set, thisMonth)
    else:
      print("Skipping PDF download (SKIP_PDF=1)")

    # Create a ZIP file containing specific files from the datev directory
    zip_filename = os.path.join(out_dir_dl, f"EXTF_{thisMonth}.zip")
    with zipfile.ZipFile(zip_filename, 'w') as zipf:
        files_to_zip = [
            f"EXTF_{thisMonth}_Payouts.csv",
            f"EXTF_{thisMonth}_Balance_Transactions.csv",
            f"EXTF_{thisMonth}_combined_revenue.csv"
        ]
        for file_name in files_to_zip:
            file_path = os.path.join(datevDir, file_name)
            if os.path.exists(file_path):
                zipf.write(file_path, arcname=file_name)
                print(f"Added {file_name} to {zip_filename}")
            else:
                print(f"File {file_name} not found, skipping.")

    print(f"ZIP file created: {zip_filename}")


if __name__ == '__main__':
  StripeDatevCli().run(sys.argv)
