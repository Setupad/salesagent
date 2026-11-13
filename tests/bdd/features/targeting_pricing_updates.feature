Feature: Reprice buyer targeting updates from saved purchase terms
  AdCP 3.1.1 media-buy/package-update.json declares targeting_overlay.
  Targeting prices and single-package atomicity refusals are ungraded seller policy.
  GAM repricing requires a draft line item starting in the future in its GAM timezone with no delivery.
  Unknown start times and ambiguous seller/buyer targeting ownership are refused.
  @T-targeting-pricing-updates-no-compounding
  Scenario: Repeated updates use current rules without compounding the purchased rate
    Given a purchased package with saved targeting pricing terms
    When the buyer updates the package targeting twice
    Then the updated targeting price is 12.75 from base 10 and discount 15
    And the adapter acknowledged both targeting updates at rate 12.75

  @T-targeting-pricing-updates-refusal
  Scenario Outline: Refused updates leave package terms unchanged
    Given a purchased package with saved targeting pricing terms
    And the targeting update case is "<case>"
    When the buyer submits the targeting update
    Then the targeting update fails with "<code>" and recovery "<recovery>"
    And the stored targeting terms remain unchanged

    Examples:
      | case            | code                     | recovery    |
      | legacy          | UNSUPPORTED_FEATURE      | correctable |
      | adapter-failure | SERVICE_UNAVAILABLE      | transient   |
      | missing-package | PACKAGE_NOT_FOUND        | correctable |
      | mixed           | UNSUPPORTED_FEATURE      | correctable |

  @T-targeting-pricing-updates-groups
  Scenario: Geo and frequency share one group and custom rules multiply
    Given a purchased package with saved targeting pricing terms
    And the targeting update case is "custom"
    When the buyer submits the targeting update
    Then the targeting update saves rate "25.5" and multiplier "3.0"

  @T-targeting-pricing-updates-gam-history
  Scenario Outline: GAM targeting update preserves inventory and delivery history
    Given a purchased package with saved targeting pricing terms
    And the GAM line item is "<state>" with price "<price>"
    When the buyer submits the targeting update
    Then GAM saves targeting with rate 12.75 and unchanged delivery history

    Examples:
      | state     | price     |
      | unstarted | changing  |
      | delivered | unchanged |

  @T-targeting-pricing-updates-gam-delivered
  Scenario: GAM refuses a delivered line item price change before mutation
    Given a purchased package with saved targeting pricing terms
    And the GAM line item is "delivered" with price "changing"
    When the buyer submits the targeting update
    Then the targeting update fails with "UNSUPPORTED_FEATURE" and recovery "correctable"
    And the stored targeting terms remain unchanged
    And GAM receives no mutations

  @T-targeting-pricing-updates-invalid
  Scenario Outline: Invalid audiences and multi-package requests fail before external calls
    Given a purchased package with saved targeting pricing terms
    And the targeting update case is "<case>"
    When the buyer submits the targeting update
    Then the targeting update fails with "<code>" and recovery "correctable"
    And the stored targeting terms remain unchanged
    And the adapter receives no targeting calls

    Examples:
      | case           | code                |
      | invalid-custom | VALIDATION_ERROR    |
      | multi-package  | UNSUPPORTED_FEATURE |

  @T-targeting-pricing-updates-revision
  Scenario: Targeting accepts a request revision and persists a new revision
    Given a purchased package with saved targeting pricing terms
    And the targeting update case is "revision"
    When the buyer submits the targeting update
    Then the targeting update succeeds and advances the revision

  @T-targeting-pricing-updates-historical
  Scenario: A historical package without targeting pricing rules keeps its stored rate
    Given a purchased package with saved targeting pricing terms
    And the targeting update case is "legacy-no-rules"
    When the buyer submits the targeting update
    Then the historical package retains rate 10.2

  @T-targeting-pricing-updates-soap
  Scenario: SOAP metadata differences do not retain the old buyer audience
    Given a purchased package with saved targeting pricing terms
    And the targeting update case is "soap-audience"
    And the GAM line item is "unstarted" with price "changing"
    When the buyer submits the targeting update
    Then GAM replaces only the buyer audience and geo criteria

  @T-targeting-pricing-updates-gam-restrictions
  Scenario: GAM refuses an update that could widen seller geo restrictions
    Given a purchased package with saved targeting pricing terms
    And the GAM line item is "ambiguous" with price "changing"
    When the buyer submits the targeting update
    Then the targeting update fails with "UNSUPPORTED_FEATURE" and recovery "correctable"
    And the stored targeting terms remain unchanged
    And GAM receives no mutations