# pipeline: v4 -> v5 (mean bench F1 +2.2 pts, reward +2.2)

Layer 2 generation 2 (`m2_20261209_140148`). Claude proposed one change; the frozen bench replayed both pipelines and the locked rule (`locked/improve_rule.py`) said keep.

**Weakness:** Wasted labels. Bench B1: 21 of 60 rows wasted (13 abstained, 8 answered below min_conf 0.8). B2: 17 of 60 wasted (6 abstained, 11 below the bar). That is 38 of 120 rows (32%) unused, while the answers the teacher does give are 91.5% (B1) and 96.3% (B2) correct. Teacher effect is large (+0.173 and +0.170 F1 over seed-only), so the bench F1 (0.693 / 0.646) is limited by how many trainable labels come through. Labeler errors are scattered over pairs: Meals->Bank fees, Cloud->Office, Travel->Office, Payroll->Advertising, Utilities->Cloud, Meals->Cloud. The live model's only confusion is Utilities & telecom -> Travel (2).

**Change:** pipeline/levers.json: min_conf 0.8 -> 0.7 (no other lever touched). pipeline/labeler_prompt.md: in '## Jev instructions', replaced 'If the line doesn't say enough, choose "can't tell": a wrong label costs more than a missing one' with an instruction to pick the best category with an honest confidence whenever a merchant, payee or purpose keyword is visible, and to use "can't tell" only when the line has no usable merchant, payee or purpose. In '## Category guidance', added a 'Telling close categories apart' list: processor-routed payments belong to the merchant (not Bank fees); digital subscriptions are Cloud & software and physical goods are Office & supplies; internet, phone and data plans are Utilities & telecom even on a trip or from a carrier that also sells software; Travel needs transport, lodging or a booking (food on a trip is Meals, supplies are Office); payroll and benefit providers are Payroll & benefits, agencies are Advertising.

**Expected:** Wasted rows per bench should fall from about 17-21 to under 10, and trained_on should rise from 39/43 toward 50+. The new rules target exactly the pairs the labeler got wrong, so labeler accuracy should stay around 90-96% even with fewer abstains. More correct training labels should lift mean bench macro-F1 by at least 1 point, with B1 gaining most because it has the most abstains. Spend stays about the same (~$0.003-0.004 per bench); the prompt grows by about 900 characters.

| bench | F1 change |
|---|---|
| B1 | +2.1 pts |
| B2 | +2.3 pts |
| **mean** | **+2.2 pts** |

Decision: accuracy: mean bench F1 +0.022 (>= +0.010), worst bench +0.021

```diff
--- live/levers.json
+++ candidate/levers.json
@@ -6,6 +6,6 @@
   "selection": "least_confident",
   "evidence_k": 3,
   "examples_per_class": 3,
-  "min_conf": 0.8,
+  "min_conf": 0.7,
   "canaries": 8
 }
--- live/labeler_prompt.md
+++ candidate/labeler_prompt.md
@@ -21,7 +21,9 @@
 ## Jev instructions
 Which spending category does this bank or card transaction line belong to? Judge by the merchant or payee and
 what a business pays them for. Use the similar human-labelled rows as evidence: they show how this company
-labels things. If the line doesn't say enough, choose "can't tell": a wrong label costs more than a missing one.
+labels things. When a merchant, payee or clear purpose keyword is visible, pick the best category and give an
+honest confidence, even if you are only fairly sure. Choose "can't tell" only when the line has no usable
+merchant, payee or purpose (e.g. just a reference number, or a generic transfer with no counterparty).
 
 ## Category guidance
 - Meals & entertainment: restaurants, cafes, food delivery, bars, event tickets, client entertainment
@@ -34,3 +36,15 @@
 - Advertising: ad platforms, marketing services, sponsored posts, promotional printing
 - Insurance: business, liability, property, vehicle and health insurance premiums and carriers
 - Utilities & telecom: electricity, gas, water, internet, phone and mobile carriers
+
+Telling close categories apart:
+- A payment routed through a card, POS or payment-app processor belongs to the merchant behind it. Only
+  fees, charges and interest the bank or processor itself keeps are Bank & payment fees.
+- Cloud & software is digital services billed by subscription or usage. Physical goods (devices,
+  peripherals, paper, furniture) are Office & supplies, whoever sells them.
+- Internet, phone, mobile and data plans are Utilities & telecom, even when the carrier also sells software
+  or the charge happens on a trip.
+- Travel needs a trip: transport, lodging or a travel booking. Food bought on a trip is Meals & entertainment;
+  supplies bought on a trip are Office & supplies.
+- Payroll providers and benefit plans are Payroll & benefits even if the name sounds like HR or marketing
+  software; ad and marketing agencies are Advertising.
```

**This PR waits for you.** Merge it to make the pipeline live (Layer 1 then runs on it); close it to reject the change (it is logged and never proposed again).
