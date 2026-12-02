from decimal import Decimal

import pytest

from src.core.database.models import PricingOption
from src.core.product_conversion import convert_product_model_to_schema
from src.core.schemas import GetProductsResponse
from src.core.tools._wire import to_wire
from tests.helpers.adcp_factories import create_test_db_product


@pytest.mark.parametrize(
    "selectable",
    [
        {"sport": {"display_name": "Sport", "values": ["basketball", "football"]}},
        {
            "cxense": {
                "display_name": "Cxense Audience Segments",
                "values": ["8pw6evgjviun"],
                "value_labels": {"8pw6evgjviun": "Car buyers"},
            }
        },
    ],
)
@pytest.mark.parametrize("adapter_type", ["google_ad_manager", "mock"])
def test_conversion_exposes_selectable_key_value_pairs_in_ext(selectable, adapter_type):
    product = create_test_db_product(
        tenant_id="selectable_targeting_test",
        targeting_template={"selectable_key_value_pairs": selectable},
    )
    product.pricing_options = [
        PricingOption.create(
            tenant_id=product.tenant_id,
            product_id=product.product_id,
            pricing_model="cpm",
            rate=Decimal("10.0"),
            currency="USD",
            is_fixed=True,
        )
    ]

    schema_product = convert_product_model_to_schema(product, adapter_type=adapter_type)

    wire_product = to_wire(GetProductsResponse(products=[schema_product]))["products"][0]
    assert wire_product["ext"]["prebid"]["selectable_key_value_pairs"] == selectable
    if adapter_type == "google_ad_manager":
        assert wire_product["overlay_support"] == {"frequency_cap_support": {"supported_per_units": ["custom"]}}
    else:
        assert "overlay_support" not in wire_product
