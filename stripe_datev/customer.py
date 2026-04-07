from datetime import datetime, timezone

import stripe

from stripe_datev import config

customers_cached = {}


def retrieveCustomer(id):
  if isinstance(id, str):
    if id in customers_cached:
      return customers_cached[id]
    cus = stripe.Customer.retrieve(id, expand=["tax_ids"])
    customers_cached[cus.id] = cus
    return cus
  elif isinstance(id, stripe.Customer):
    customers_cached[id.id] = id
    return id
  else:
    raise Exception("Unexpected retrieveCustomer() argument: {}".format(id))


def getCustomerName(customer):
  if getattr(customer, "deleted", False):
    return customer.id
  if customer.description is not None:
    return customer.description
  else:
    return customer.name


tax_ids_cached = {}


def getCustomerTaxId(customer):
  if "tax_ids" in customer:
    tax_id = next((tax_id for tax_id in customer.tax_ids.data if tax_id.type ==
                  "eu_vat" and tax_id.verification.status == "verified"), None)
    tax_id = tax_id.value if tax_id is not None else None
  else:
    if customer.id in tax_ids_cached:
      return tax_ids_cached[customer.id]
    ids = stripe.Customer.list_tax_ids(customer.id, limit=10).data
    tax_id = ids[0]["value"] if len(ids) > 0 else None
    tax_ids_cached[customer.id] = tax_id
  return tax_id


country_codes_eu = [
  "AT",
  "BE",
  "BG",
  "CY",
  "CZ",
  "DK",
  "EE",
  "FI",
  "FR",
  "DE",
  "GR",
  "HU",
  "IE",
  "IT",
  "LV",
  "LT",
  "LU",
  "MT",
  "NL",
  "PL",
  "PT",
  "RO",
  "SK",
  "SI",
  "ES",
  "SE",
  "CY"
]

es_canary_islands = [
  "TF",

]


def getAccountingProps(customer, invoice=None):
  props = {
    "vat_region": "World",
  }

  if invoice is None or datetime.fromtimestamp(
      invoice.status_transitions.finalized_at, timezone.utc
  ) >= datetime(2023, 10, 1, 0, 0).astimezone(config.accounting_tz):
    if not getattr(customer.metadata, "accountNumber", None):
      print(customer)
      raise Exception("Expected 'accountNumber' in metadata")
    props["customer_account"] = customer.metadata["accountNumber"]
  else:
    props["customer_account"] = config.sammel_debitor

  address = customer.address
  if invoice is not None:
    customer_address = getattr(invoice, "customer_address", None)
    customer_shipping = getattr(invoice, "customer_shipping", None)
    if customer_address is not None:
      address = customer_address
    elif customer_shipping is not None and customer_shipping.address is not None:
      address = customer_shipping.address

  # print(invoice)
  if address is None:
    print("Warning: customer without address", customer.id)
  country = address.country
  state = address.state

  invoice_tax = None
  if invoice is not None:
    total_taxes = getattr(invoice, "total_taxes", None) or []
    invoice_tax = sum(t["amount"] for t in total_taxes) if total_taxes else None

  # use tax status at time of invoice creation
  if invoice is not None and "customer_tax_exempt" in invoice:
    tax_exempt = invoice["customer_tax_exempt"]
  else:
    tax_exempt = customer.tax_exempt

  vat_id = getCustomerTaxId(customer)

  props = dict(props, **{
    "country": country,
    "vat_id": vat_id,
    "tax_exempt": tax_exempt,
    "invoice_tax": invoice_tax,
    "datev_tax_key": "",
    "prap_datev_tax_key": config.prap_datev_tax_key
  })

  if country == "DE":
    if invoice is not None and invoice_tax is None:
      print("Warning: no tax in DE invoice", invoice["id"])
    if tax_exempt != "none":
      print("Warning: DE customer tax status is", tax_exempt, customer.id)
    props["revenue_account"] = config.account_rev_germany
    props["datev_tax_key"] = config.datev_tax_key_rev_germany
    props["vat_region"] = "DE"
    return props

  if country in country_codes_eu:
    props["vat_region"] = "EU"

  if (tax_exempt == "reverse" or tax_exempt == "exempt" or invoice_tax is None or (invoice_tax == 0 and getattr(invoice, "total", 0) != 0)):
    if invoice is not None:
      if tax_exempt == "exempt":
        print("Warning: tax exempt customer, treating like 'reverse'", customer.id)
        props["tax_exempt"] = "reverse"
      if tax_exempt == "none":
        print("Warning: taxable customer without tax on invoice, treating like 'reverse'",
              customer.id, getattr(invoice, "id", "n/a") if invoice is not None else "n/a")
        props["tax_exempt"] = "reverse"
      if not (invoice_tax is None or invoice_tax == 0):
        print("Warning: tax on invoice of reverse charge customer",
              getattr(invoice, "id", "n/a") if invoice is not None else "n/a")
      if country in country_codes_eu and vat_id is None:
        if country == "ES" and state in es_canary_islands:
          print("Warning: Canary Islands customer without VAT ID", customer.id)
        else:
          print("Warning: EU reverse charge customer without VAT ID", customer.id)

    if country in country_codes_eu and vat_id is not None:
      props["revenue_account"] = config.account_rev_eu_reverse
      props["datev_tax_key"] = config.datev_tax_key_rev_eu_reverse
    else:
      props["revenue_account"] = config.account_rev_world
      props["datev_tax_key"] = config.datev_tax_key_rev_word

    return props

  elif tax_exempt == "none":
    # print("Warning: configure taxation for", country, "customer", customer.id)
    props["revenue_account"] = config.account_rev_moss
    props["datev_tax_key"] = config.datev_tax_key_rev_moss
    # Unter Bagtellgrenze MOSS
    pass

  else:
    print("Warning: unknown tax status for customer", customer.id)

    props["revenue_account"] = config.account_rev_germany
  return props




