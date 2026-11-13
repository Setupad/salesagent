@targeting-pricing-forecast
Feature: Exact package forecasts use the buyer's targeted fixed price
  AdCP 3.1.1 pricing-models: How It Works and Clear Expectations.
  Targeting multipliers and advertiser discounts are ungraded seller policy.

  @T-targeting-pricing-forecast-failure
  Scenario Outline: Failed exact forecasts retain the discovery prices
    Given a targeting-priced forecast catalog with a 15 percent buyer discount
    And the targeting forecast provider fails with "<failure>"
    When the buyer checks targeting-priced packages with overlay "geo-custom"
    Then the failed targeting refinement leaves both discovery prices unchanged
    And targeting-priced discovery leaves the stored catalog unchanged

    Examples:
      | failure |
      | value   |
      | runtime |

  @T-targeting-pricing-forecast-price
  Scenario Outline: Selected fixed options and forecast goals share one effective price
    Given a targeting-priced forecast catalog with a 15 percent buyer discount
    When the buyer checks targeting-priced packages with overlay "<overlay>"
    Then the selected forecast price is <rate> and the other fixed price is 17
    And GAM forecasts at <rate> with budget 1020
    And targeting-priced discovery leaves the stored catalog unchanged
    When the buyer checks targeting-priced packages with overlay "<overlay>"
    Then the selected forecast price is <rate> and the other fixed price is 17

    Examples:
      | overlay    | rate |
      | none       | 8.5  |
      | geo        | 10.2 |
      | geo-cap    | 10.2 |
      | geo-custom | 15.3 |

  @T-targeting-pricing-forecast-no-compounding
  Scenario: Successive refinements start from the original catalog price
    Given a targeting-priced forecast catalog with a 15 percent buyer discount
    When the buyer checks targeting-priced packages with overlay "geo-custom"
    Then the selected forecast price is 15.3 and the other fixed price is 17
    And GAM forecasts at 15.3 with budget 1020
    When the buyer checks targeting-priced packages with overlay "geo"
    Then the selected forecast price is 10.2 and the other fixed price is 17
    And GAM forecasts at 10.2 with budget 1020
    When the buyer checks targeting-priced packages with overlay "none"
    Then the selected forecast price is 8.5 and the other fixed price is 17
    And GAM forecasts at 8.5 with budget 1020
    And targeting-priced discovery leaves the stored catalog unchanged