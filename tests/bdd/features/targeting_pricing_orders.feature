@requires_db @targeting-pricing-orders
Feature: New orders save the agreed targeted fixed price
  AdCP 3.1.1 pricing-models: buyers select a discovered pricing_option_id.
  Clear Expectations requires agreement on pricing before launch.
  AdCP 3.1.1 core/package.json price_breakdown inherits pricing-options/price-breakdown.json.
  The breakdown carries list_price and sequential fee/discount adjustments, without a final-price field.
  This targeted package breakdown is ungraded by a conformance storyboard.
  Targeting stacking and discount snapshots are ungraded seller policy.

  @T-targeting-pricing-orders-fixed
  Scenario Outline: Fixed orders quote buyer overlays and save the matched pricing terms
    Given a targeting-priced order catalog using "fixed" pricing
    When the buyer orders targeting-priced inventory with overlay "<overlay>"
    Then the targeted order saves rate <rate> and multiplier <multiplier>
    And the buyer receives the saved targeted price without changing the budget

    Examples:
      | overlay    | rate | multiplier |
      | none       | 8.5  | 1          |
      | geo        | 10.2 | 1.2        |
      | cap        | 10.2 | 1.2        |
      | geo-cap    | 10.2 | 1.2        |
      | geo-custom | 15.3 | 1.8        |

  @T-targeting-pricing-orders-auction
  Scenario: Auction bids and floors stay unchanged under targeted pricing rules
    Given a targeting-priced order catalog using "auction" pricing
    When the buyer orders targeting-priced inventory with overlay "geo-custom"
    Then the targeted auction retains bid 5 and floor 2 without fixed-price adjustments