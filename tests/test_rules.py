import time

import pytest

from app import rules


def extract(text):
    return rules.extract(text)


@pytest.mark.parametrize("payload", [
    " " * 200_000,
    "\n" * 200_000,
    "Total" + " " * 200_000 + "x",
    ("Item" + " " * 60) * 5_000,
    "1" * 300_000,
])
def test_hostile_input_is_fast(payload):
    start = time.perf_counter()
    extract(payload)
    assert time.perf_counter() - start < 1.0


def test_label_word_boundaries():
    inv, _ = extract("Fromagerie Bob\nInvoice Notes: paid by cheque\nTaxi fare  1  45.00  45.00\nTotal: 45.00 CAD")
    assert inv.vendor_name == "Fromagerie Bob"
    assert inv.invoice_number is None
    assert inv.tax is None
    assert inv.line_items[0].description == "Taxi fare"


def test_vendor_needs_colon_label():
    inv, _ = extract("From the desk of Bob\nTotal: 10.00")
    assert inv.vendor_name == "From the desk of Bob"
    inv, _ = extract("INVOICE\nFrom: Acme Ltd.\nTotal: 10.00")
    assert inv.vendor_name == "Acme Ltd."


def test_title_line_skipped_and_bom_stripped():
    inv, _ = extract("﻿INVOICE\nInvoice #: X1\nAcme Supply Co.\nTotal: 5.00")
    assert inv.vendor_name == "Acme Supply Co."
    assert inv.invoice_number == "X1"


def test_taxable_and_registration_lines_ignored():
    inv, _ = extract("Acme\nTaxable amount: 100.00\nHST Reg #: 12345 6789.00\nSubtotal: 100.00\nGST: 5.00\nTotal: 105.00")
    assert inv.tax == 5.00


def test_tax_total_not_double_counted():
    inv, warnings = extract("Acme\nSubtotal: 100.00\nGST: 5.00\nPST: 7.00\nTax Total: 12.00\nTotal: 112.00")
    assert inv.tax == 12.00
    assert warnings == [] or all("does not equal" not in w for w in warnings)


def test_balance_due_beats_total():
    inv, _ = extract("Acme\nTotal: 100.00\nDeposit paid: -50.00\nBalance Due: 50.00")
    assert inv.total == 50.00


def test_total_with_currency_and_no_cents():
    assert extract("Acme\nTOTAL CAD $105.00")[0].total == 105.00
    assert extract("Acme\nTotal: $1,250")[0].total == 1250.00


def test_amounts_do_not_join_across_lines():
    assert extract("Acme\nTotal: 12\n345.00")[0].total == 12.00


def test_two_dates_on_one_line():
    inv, _ = extract("Acme\nInvoice Date: 2026-11-14    Due Date: 2026-12-14\nTotal: 1.00")
    assert (inv.invoice_date, inv.due_date) == ("2026-11-14", "2026-12-14")


def test_month_name_dates():
    inv, _ = extract("Acme\nDate: Sept. 14, 2026\nDue: 1 Dec 2026\nTotal: 1.00")
    assert (inv.invoice_date, inv.due_date) == ("2026-09-14", "2026-12-01")


def test_ambiguous_slash_date_warns():
    inv, warnings = extract("Acme\nDate: 03/04/2026\nTotal: 1.00")
    assert inv.invoice_date is None
    assert any("day/month" in w for w in warnings)
    assert extract("Acme\nDate: 25/04/2026\nTotal: 1.00")[0].invoice_date == "2026-04-25"


def test_discount_does_not_trigger_mismatch_warning():
    _, warnings = extract("Acme\nSubtotal: 100.00\nDiscount: -10.00\nGST: 4.50\nTotal: 94.50")
    assert not any("does not equal" in w for w in warnings)


def test_currency_prefix():
    assert extract("Acme\nTotal: C$20.00")[0].currency == "CAD"
