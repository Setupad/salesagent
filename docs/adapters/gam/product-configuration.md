# GAM product configuration

How to configure Google Ad Manager (GAM) trafficking settings for products in the Prebid Sales Agent. The configuration system separates user-facing AdCP product fields from the internal GAM fields that line item creation requires.

## Contents

- [Overview](#overview)
- [Quick start](#quick-start)
- [Select custom creative templates](#select-custom-creative-templates)
- [Set device category targeting](#set-device-category-targeting)
- [Day and hour targeting](#day-and-hour-targeting)
- [Configuration workflow](#configuration-workflow)
- [Line item type selection](#line-item-type-selection)
- [Field reference](#field-reference)
- [Testing](#testing)
- [Troubleshooting](#troubleshooting)
- [API reference](#api-reference)
- [Best practices](#best-practices)
- [Related documentation](#related-documentation)

## Overview

The configuration model distinguishes three layers:

- **AdCP fields**: Price, formats, countries — visible to buyers.
- **GAM fields**: Priority, inventory targeting, creative placeholders — internal only.
- **`implementation_config`**: The JSONB column on the products table that stores all GAM-specific settings.

The following diagram shows how a product's GAM configuration flows from creation to a live line item:

```mermaid
flowchart LR
    Create["Product creation\n(Admin UI)"] --> Defaults["Smart defaults\nGAMProductConfigService"]
    Defaults --> UI["GAM config UI\n/adapters/gam/config/..."]
    UI --> Validate["validate_config()"]
    Validate --> Buy["Media buy creation"]
    Buy --> LI["GAM line item"]
```

For where adapters sit in the overall system, see [Architecture](../../development/architecture.md). For the adapter interface itself, see [Creating an adapter](../creating-an-adapter.md).

## Quick start

1. Create the product in the Admin UI (name, price, delivery type, formats). The system generates a default GAM configuration from the delivery type and formats.
2. On the product edit page, click **Configure GAM Adapter** to open the GAM configuration UI.
3. Use the inventory picker to select ad units or placements.
4. Adjust priority and other settings if needed.
5. Save the configuration.
6. Create a media buy. The adapter creates the GAM line items from the stored configuration. If a product still has no configuration at media buy time, the system generates defaults then.

## Select custom creative templates

The product form lists active, user-defined creative templates from your
tenant's Google Ad Manager network.

1. In the product form, open **GAM Custom Creative Templates**.
2. Select a template by name.
3. Click **Add template** to see its variable types and required fields.
4. For a display template, select one or more **Display** sizes on the product
   or its inventory profile.
5. Save the product.

The seller publishes one AdCP format per template and display size in
`get_products` and `list_creative_formats`. Interstitial templates use `1×1`.
Native eligibility alone does not change a template's display sizes.

Use the format's `format_id` in `sync_creatives`. In `assets`, use the exact
`asset_id` from each format entry as the key. Submit text, list choices, and
integer values as `text` assets. For integers, put the decimal string in
`content`. Submit links and downloadable files as `url` assets. Supply the
`destination_url` asset if the format declares it. The adapter downloads file
assets and sends the bytes to GAM when it traffics the creative.

Reference the creative on a package for a product that offers its format.
The GAM adapter creates and attaches the creative; you do not need a separate
Creative Agent.

This flow uses structured references and asset keys from [AdCP 3.1.1 creative
formats](https://github.com/adcontextprotocol/adcp/blob/v3.1.1/docs/creative/formats.mdx)
and [AdCP 3.1.1 creative sync](https://github.com/adcontextprotocol/adcp/blob/v3.1.1/docs/creative/task-reference/sync_creatives.mdx).
The [Creative reception storyboard](https://github.com/adcontextprotocol/adcp/blob/v3.1.1/dist/compliance/3.1.1/domains/media-buy/scenarios/creative_reception.yaml)
covers discovery and sync. It does not grade GAM template variables or trafficking.

## Set device category targeting

In the admin UI, edit a GAM product and find **GAM targeting**. Select
**Include** to limit delivery to the selected device categories, or select
**Exclude** to block categories. To clear a category's setting, select
**No selection**, then save the product.

The editor loads categories from the tenant's GAM network. The settings apply
to forecasts and line items created from the product. They don't change line
items already in GAM.

## Day and hour targeting

Set `packages[].targeting_overlay.daypart_targets` when creating a media buy
to restrict GAM delivery to recurring weekly windows. For example, this overlay
targets every Friday from 12:00 inclusive to 14:00 exclusive during the flight:

```json
{
  "daypart_targets": [
    {
      "days": ["friday"],
      "start_hour": 12,
      "end_hour": 14
    }
  ]
}
```

Each entry can name multiple days. Add separate entries for separate windows.
Hours use the GAM network's publisher time zone (`PUBLISHER`), not the buyer's
browser time zone or the campaign timestamp's offset. Omit `daypart_targets`
to leave delivery unrestricted by day and hour.

The accepted AdCP fields use whole hours: `start_hour` is 0-23, `end_hour` is
1-24, and the end must follow the start. Use 0-24 for an entire day. Split an
overnight window into two entries on consecutive days. The adapter merges
overlapping, adjacent, and duplicate windows on each day before sending them
to GAM. Labels remain descriptive and do not change delivery.

This integration applies during line item creation. `update_media_buy` stores
targeting changes locally but does not synchronize them to GAM; avoid using it
to change a live delivery schedule.

Contract: [AdCP 3.1.1 daypart target schema](https://github.com/adcontextprotocol/adcp/blob/v3.1.1/dist/schemas/3.1.1/core/daypart-target.json)
and [targeting overlay schema](https://github.com/adcontextprotocol/adcp/blob/v3.1.1/dist/schemas/3.1.1/core/targeting.json).
The pinned conformance storyboards do not grade this translation.
GAM supports quarter-hour values, but the pinned AdCP request exposes only hours.
See [GAM daypart targeting](https://developers.google.com/ad-manager/api/reference/v202511/LineItemService.DayPartTargeting),
[time of day](https://developers.google.com/ad-manager/api/reference/v202511/LineItemService.TimeOfDay),
and [daypart errors](https://developers.google.com/ad-manager/api/reference/v202511/LineItemService.DayPartTargetingError).

## Configuration workflow

### Smart default generation

`GAMProductConfigService.generate_default_config()` derives defaults from the product's delivery type. Creative placeholders are derived from the product's formats.

Guaranteed products:

```json
{
  "cost_type": "CPM",
  "line_item_type": "STANDARD",
  "priority": 6,
  "primary_goal_type": "DAILY",
  "primary_goal_unit_type": "IMPRESSIONS",
  "delivery_rate_type": "EVENLY",
  "creative_rotation_type": "EVEN",
  "non_guaranteed_automation": "manual",
  "include_descendants": true,
  "creative_placeholders": ["..."]
}
```

Non-guaranteed products:

```json
{
  "cost_type": "CPM",
  "line_item_type": "PRICE_PRIORITY",
  "priority": 10,
  "primary_goal_type": "NONE",
  "primary_goal_unit_type": "IMPRESSIONS",
  "delivery_rate_type": "AS_FAST_AS_POSSIBLE",
  "creative_rotation_type": "OPTIMIZED",
  "non_guaranteed_automation": "confirmation_required",
  "include_descendants": true,
  "creative_placeholders": ["..."]
}
```

### GAM configuration UI

Open the product edit page in the Admin UI and click **Configure GAM Adapter**. The UI is served at `/adapters/gam/config/<tenant_id>/<product_id>`.

The UI provides the following features:

- Searchable inventory picker for ad units and placements
- Priority selection (1-16)
- Frequency cap configuration
- Creative placeholder management
- Custom targeting options

### Validation

`GAMProductConfigService.validate_config()` checks the configuration when you save it and again when a media buy is created:

- `priority` and `creative_placeholders` are present.
- `priority` is an integer between 1 and 16.
- Every creative placeholder has a `width` and a `height`.
- `line_item_type`, if present, is one of the valid values.

If no inventory targeting is set, validation passes but the adapter logs a warning and falls back to the network root ad unit.

At media buy creation, a missing or invalid configuration fails with an explicit error message.

## Line item type selection

You can set `line_item_type` explicitly, but you don't have to: when it is absent, `PricingCompatibility.select_line_item_type()` (in `src/adapters/gam/pricing_compatibility.py`) picks the type from the pricing model and the delivery guarantee. An explicit type that is incompatible with the pricing model is rejected with a `ValueError`.

The following decision tree shows how the adapter selects the line item type:

```mermaid
flowchart TD
    Start["Pricing model + guarantee"] --> OV{"line_item_type set in\nimplementation_config?"}
    OV -->|"yes"| CHK{"Compatible with the\npricing model?"}
    CHK -->|"no"| ERR["Error: incompatible\nline item type"]
    CHK -->|"yes"| USE["Use the configured type"]
    OV -->|"no"| FR{"flat_rate?"}
    FR -->|"yes"| SP["SPONSORSHIP\nbilled as CPD:\ntotal budget / flight days"]
    FR -->|"no"| VC{"vcpm?"}
    VC -->|"yes"| ST["STANDARD\nGAM supports VCPM\nonly on STANDARD"]
    VC -->|"no"| G{"Guaranteed\ndelivery?"}
    G -->|"yes"| ST2["STANDARD"]
    G -->|"no"| PP["PRICE_PRIORITY"]
```

CPD (cost per day) is a GAM cost type, not an AdCP pricing model — the adapter uses it internally to translate flat-rate pricing into GAM's native flat-fee model.

## Field reference

The authoritative field list is the `GAMImplementationConfig` schema in `src/adapters/gam_implementation_config_schema.py`. The fields you set most often are described here.

### Validated fields

#### Priority

- **Field**: `priority` (required)
- **Type**: Integer, 1-16, where 1 is the highest priority
- **Defaults**: 6 for guaranteed, 10 for non-guaranteed
- **Guidelines**:
  - 1-4: Reserved for emergency or critical campaigns
  - 4-6: Guaranteed inventory
  - 8-12: Non-guaranteed and price priority
  - 16: House ads

#### Creative placeholders

- **Field**: `creative_placeholders` (required)
- **Type**: Array of objects
- **Structure**:

  ```json
  [
    {
      "width": 300,
      "height": 250,
      "expected_creative_count": 1,
      "is_native": false
    }
  ]
  ```

- **Auto-generated**: Derived from the product's formats

#### Line item type

- **Field**: `line_item_type` (optional)
- **Type**: String enum
- **Values**: `STANDARD`, `PRICE_PRIORITY`, `SPONSORSHIP`, `NETWORK`, `BULK`, `HOUSE`
- **Behavior**: When absent, the adapter selects the type from the pricing model — see [Line item type selection](#line-item-type-selection)

### Optional fields

#### Primary goal

- **Fields**: `primary_goal_type` (`DAILY`, `LIFETIME`, `NONE`) and `primary_goal_unit_type` (`IMPRESSIONS`, `CLICKS`, `VIEWABLE_IMPRESSIONS`)
- **Defaults**: `DAILY` for guaranteed, `NONE` for non-guaranteed; unit defaults to `IMPRESSIONS`

#### Inventory targeting

- **Fields**: `targeted_ad_unit_ids`, `excluded_ad_unit_ids`, `targeted_placement_ids` (arrays of strings), `include_descendants` (boolean, default `true`)
- **Behavior**: If no targeting is specified, the adapter uses the network root ad unit
- **Best practice**: Always specify targeting for production campaigns. GAM requires numeric IDs.

#### On-site creative previews

In the product editor, set **GAM On-site preview page URL** to a publisher page with
an ad slot that matches the targeted ad unit and creative size. Leave the field
blank to omit the preview page.

To request preview links along with campaign status, call `get_media_buys`:

```json
{
  "media_buy_ids": ["buy_123"],
  "ext": {"gam": {"include_on_site_previews": true}}
}
```

Read `media_buys[].packages[].ext.gam.on_site_previews[]` for the
`creative_id` and `url` of each preview. For native ads, Google Ad Manager
can return multiple links for one creative, identified by `native_style_id`.
The sibling `on_site_preview_unavailable_creative_ids` lists approved creatives
without an available link. A preview failure does not change campaign status.

Preview links require a confirmed association in Google Ad Manager and a
recorded platform creative ID for that line item. Associations created before
the seller recorded these IDs can lack preview links.

This seller extension uses the `ext` fields in the AdCP 3.1.1
[`get_media_buys` request schema](https://github.com/adcontextprotocol/adcp/blob/v3.1.1/static/schemas/source/media-buy/get-media-buys-request.json)
and
[`get_media_buys` response schema](https://github.com/adcontextprotocol/adcp/blob/v3.1.1/static/schemas/source/media-buy/get-media-buys-response.json).

#### Frequency caps

Buyers choose the cap in `packages[].targeting_overlay.frequency_cap`. For example:

```json
{
  "max_impressions": 1,
  "per": "custom",
  "window": {"interval": 1, "unit": "days"}
}
```

Google Ad Manager (GAM) counts impressions against the available user identifier.
It doesn't guarantee that it recognizes the same person across devices.
The adapter accepts only `custom` for `per`.

For GAM products, `get_products` publishes `overlay_support.frequency_cap_support.supported_per_units: ["custom"]`.
This optional response field follows the [AdCP 3.2.2 product capability shape](https://github.com/adcontextprotocol/adcp/blob/v3.2.2/dist/schemas/3.2.2/core/frequency-cap-constraints.json).
The agent still serves [AdCP 3.1.1](https://github.com/adcontextprotocol/adcp/blob/v3.1.1/dist/schemas/3.1.1/core/product.json), which permits additional product fields.
The [3.1.1 frequency-cap enforcement scenario](https://github.com/adcontextprotocol/adcp/blob/v3.1.1/dist/compliance/3.1.1/domains/media-buy/scenarios/frequency_cap_enforcement.yaml) tests `individuals`, not this GAM-specific counting unit.

The following configuration applies to caps set by the seller, independently of buyer caps:

- **Field**: `frequency_caps`
- **Type**: Array of objects
- **Structure**:

  ```json
  [
    {
      "max_impressions": 3,
      "time_unit": "DAY",
      "time_range": 1
    }
  ]
  ```

- **Time units**: `MINUTE`, `HOUR`, `DAY`, `WEEK`, `MONTH`, `LIFETIME`

#### Creative rotation

- **Field**: `creative_rotation_type`
- **Values**: `EVEN`, `OPTIMIZED`, `MANUAL`, `SEQUENTIAL`
- **Defaults**: `EVEN` for guaranteed, `OPTIMIZED` for non-guaranteed

#### Delivery rate

- **Field**: `delivery_rate_type`
- **Values**: `EVENLY`, `FRONTLOADED`, `AS_FAST_AS_POSSIBLE`
- **Defaults**: `EVENLY` for guaranteed, `AS_FAST_AS_POSSIBLE` for non-guaranteed

#### Custom targeting

- **Field**: `custom_targeting_keys`
- **Type**: JSON object
- **Example**:

  ```json
  {
    "sport": ["football", "basketball"],
    "geo": ["us-ny", "us-ca"]
  }
  ```

#### Non-guaranteed automation

- **Field**: `non_guaranteed_automation`
- **Values**: `automatic` (instant activation), `confirmation_required` (human approval, then automatic activation), `manual` (a human handles all steps)
- **Defaults**: `manual` for guaranteed, `confirmation_required` for non-guaranteed

## Testing

### Test the configuration UI

```bash
# Start Docker services
docker compose up -d

# Open the Admin UI
open http://localhost:8000
```

In the Admin UI, open a product, click **Configure GAM Adapter**, and exercise the inventory picker, priority setting, and save-time validation.

### Verify the stored configuration

Through the database:

```sql
SELECT
  product_id,
  name,
  delivery_type,
  implementation_config->>'line_item_type' as line_item_type,
  implementation_config->>'priority' as priority
FROM products
WHERE implementation_config IS NOT NULL;
```

Through the Admin UI:

1. Open a product and click **Configure GAM Adapter**.
2. Verify that the fields are populated.
3. Make a change and save it.
4. Reload the page and confirm that the change persists.

### Test media buy creation

- With a valid configuration: create a media buy for the product. It succeeds and creates a GAM line item.
- With an invalid configuration: remove a required field from `implementation_config` and attempt to create a media buy. It fails with an explicit validation error.

For the automated end-to-end stack, see [E2E testing](../../development/e2e-testing.md). For real-GAM manual tests, see [Testing setup](testing-setup.md).

## Troubleshooting

### "GAM configuration validation failed"

- **Cause**: Required fields are missing from `implementation_config`.
- **Fix**: Click **Configure GAM Adapter** on the product and complete the required fields.

### Inventory picker not loading

- **Cause**: No inventory has been synced for the tenant.
- **Fix**: Run an inventory sync from the Admin UI's inventory browser (**Sync All**).

## API reference

### GAM configuration service

```python
from src.services.gam_product_config_service import GAMProductConfigService

service = GAMProductConfigService()

# Generate defaults
config = service.generate_default_config(
    delivery_type="guaranteed",
    formats=["display_300x250"],
)

# Validate a config
is_valid, error_msg = service.validate_config(config)

# Parse GAM config form data
impl_config = service.parse_form_config(request.form)
```

### Inventory list endpoint

```http
GET /api/tenant/{tenant_id}/inventory-list
  ?type=ad_unit
  &search=sports
  &status=ACTIVE
```

Query parameters:

- `type`: `ad_unit` or `placement`; omit for both.
- `search`: Case-insensitive partial match on the name.
- `status`: Defaults to `ACTIVE`; use `ALL` for all statuses.
- `ids`: Comma-separated inventory IDs to fetch directly, bypassing the result limit.

Response:

```json
{
  "items": [
    {
      "id": "123456",
      "name": "Sports Homepage",
      "path": ["Sports", "Homepage"],
      "type": "ad_unit",
      "status": "ACTIVE"
    }
  ],
  "count": 1,
  "has_more": false
}
```

## Best practices

### Priority

- **Emergency or critical**: 1-4 (use sparingly)
- **Guaranteed**: 4-6
- **Non-guaranteed**: 8-12
- **House ads**: 16

### Inventory targeting

- Always specify ad units or placements rather than relying on the network-root fallback.
- Use placements for grouped inventory.
- Use ad units with `include_descendants` for hierarchies.
- Test targeting in GAM before production.

### Creative placeholders

- Match the product's formats exactly.
- Set `expected_creative_count` to the number of creatives you expect per size.
- Set `is_native: true` for native formats.

### Frequency caps

- Set reasonable caps (3-5 per day is typical).
- Use `LIFETIME` caps for awareness campaigns.
- Test the impact on delivery before production, and monitor fill rate after enabling caps.

## Related documentation

- [GAM adapter overview](README.md) — supported features and pricing model mapping
- [Testing setup](testing-setup.md) — real-GAM manual test configuration
- [Creating an adapter](../creating-an-adapter.md) — the adapter interface this configuration feeds
- [Architecture](../../development/architecture.md) — where adapters sit in the system
- [E2E testing](../../development/e2e-testing.md) — the automated test stack
