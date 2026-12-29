"""Silver purity support without changing rate arithmetic or hallmark rules."""

import csv
import io

import pytest
from pydantic import ValidationError

from billing_sales import SaleLine
from catalogue_bulk_data import HEADERS, plan


def silver_row(purity):
    return {
        "sku": "SILVER-PURITY-TEST",
        "name": "Synthetic silver item",
        "category": "Silver",
        "metalType": "silver",
        "purity": purity,
        "productType": "Ring",
        "stock": "1",
        "metalWeight": "2",
        "useDynamicPricing": "true",
        "makingCharge": "0",
        "stoneCharge": "0",
        "diamondCharge": "0",
        "shippingCharge": "0",
        "wastagePercent": "0",
        "gstPercent": "3",
        "readyToShip": "false",
        "madeToOrder": "true",
        "handlingDays": "5",
        "manufacturingDays": "7",
        "sizeAdjustmentDays": "0",
        "image1": "https://example.com/test.jpg",
    }


def import_plan(row):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=HEADERS)
    writer.writeheader()
    writer.writerow(row)
    return plan(stream.getvalue(), "", {"silver": 100})


@pytest.mark.parametrize("purity", ["800", "925", "999"])
def test_silver_import_retains_purity_and_rate_formula(purity):
    products, photos = import_plan(silver_row(purity))
    assert products[0]["price"] == "206.00"
    assert products[0]["data"]["purity"] == purity
    assert products[0]["data"]["active"] is False
    assert photos == {}


@pytest.mark.parametrize("purity", ["9325", "998", "22K"])
def test_silver_import_rejects_unsupported_purity(purity):
    with pytest.raises(ValueError, match="Metal and purity"):
        import_plan(silver_row(purity))


def test_silver_999_does_not_accept_gold_huid():
    row = silver_row("999") | {"huid": "ABC123"}
    with pytest.raises(ValueError, match="HUID"):
        import_plan(row)


def sale_line(purity):
    return SaleLine(
        source_item_id=1,
        description="Synthetic silver item",
        hsn="7113",
        quantity=1,
        uqc="NOS",
        material="Silver",
        purity=purity,
        gross_weight_micrograms_each=2000000,
        net_weight_micrograms_each=2000000,
        metal_rate_paise_per_gram=10000,
        gst_basis_points=300,
    )


@pytest.mark.parametrize("purity", ["800", "925", "999"])
def test_billing_accepts_supported_silver_purity(purity):
    assert sale_line(purity).purity == purity


def test_billing_rejects_malformed_purity():
    with pytest.raises(ValidationError):
        sale_line("9325")
