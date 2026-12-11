# Knowledge base notes

Produced by `python -m eval.audit_labels` (numbers) plus a read of all 25 files (claims). Every claim below was checked against the file text; keyword checks are noted where used.

## Inventory

- 25 files, 19,629 characters (25,695 bytes; Devanagari is 3 bytes per character). Token counts are not measured: use your provider's tokenizer before costing a whole-KB-in-prompt arm.
- 7 English/Nepali twin pairs: 03/06 hours, 04/05 pricing, 07/08 trial, 11/12 personal training, 13/14 payments, 16/17 refunds, 22/23 women-only hours.
- 11 English-only files (no Nepali twin): 01, 02, 09, 10, 15, 18, 19, 20, 21, 24, 25. A Devanagari question about these must retrieve English text.
- Splitting on `##`/`###` headings gives 55 chunks. The longest is 1,017 characters (19-amenities, one table); 04's longest section is 917. No chunk needs further splitting, whereas the baseline's 800-character windows cut 04 into four pieces and 19 in two.

## Twins are not equivalent (checked by keyword search and numeric diff)

- 06 has no holiday rules (no Dashain, Laxmi Puja or New Year closures). Only 03 does.
- 05 has no guest passes, no All-Branch add-on (NPR 1,200), no transfer fee (NPR 1,500) and no note on the 12-month Jhamsikhel surcharge.
- 14 has no rule excluding cards issued outside Nepal and no receipt or invoice-by-email rules.
- 12 gives the validity windows but not the 'unused sessions are not refunded or extended' rule or the 'Premium sessions do not roll over' rule.
- 17 has no PT-package refund rule and no 'cannot refund to a different person's account' rule. (It does mention that a membership can be transferred once.)
- 08 does not say what a trial includes (gym floor plus one class) or which IDs are accepted.
- Consequence: retrieve at twin-group level and let the English file answer when the Nepali twin is silent. Two eval rows depend on this (c059 holiday rule; any guest-pass question).

## Contradictions and ambiguities inside the KB (report to the tenant, do not patch in code)

1. **12-month surcharge:** 04 says Premium at Jhamsikhel costs 'NPR 500 per month (NPR 5,500 extra on a 12-month plan)'. 12 x 500 is 6,000. The engine should quote the monthly figure and not compute a 12-month total. (Lint K02 finds this mechanically.)
2. **Dashain:** 03 says branches close 'on the first day of Dashain (Ghatasthapana is a normal day)'. In the usual calendar Ghatasthapana is the first day of Dashain, so the sentence disagrees with itself. The engine can only repeat the KB wording. This is why c059's corrected reference states both halves.
3. **Holiday hours:** 'On all other public holidays branches run Sunday hours'. Baluwatar is closed on Sundays, so it is unclear whether Baluwatar opens on those holidays.
4. **Contact hours:** 25 gives the landline as Monday to Friday 09:00 to 18:00; `business_profile.json` gives escalation hours as Sun-Fri 09:00-18:00. Templates should quote 25 only.
5. **Corporate registration fee (lower confidence):** 04 waives the registration fee on 12-month plans; 24 says employees 'still pay the registration fee unless the employer covers it' on a corporate plan (minimum 6-month term). A corporate employee on a 12-month plan gets two different answers.

## Time-bound statements

- 04: 'Prices effective from 1 Shrawan 2082 (July 2025) and are reviewed once a year'. A review was due around July 2026 and the file shows none.
- 10: 'The schedule is reviewed each Shrawan'. Same issue.
- 02: 'none are planned for 2026'. This is December 2026, so the statement is about to expire.
- Build in a KB-freshness note in NOTES.md; a production bot should show the effective date or route price questions to the desk when the file is more than a year old.

## Formats the numeric guard and retrieval must normalise

- Times: English files use 24-hour (21:30, 16:00); Nepali files use 12-hour with day-part words and Devanagari digits. A correct Nepali reply to an English-only source will contain '4:00' where the source says '16:00'.
- Money: 'NPR 3,500' in English; the Nepali rupee abbreviation plus Devanagari digits and Indian-style or plain commas in Nepali.
- Branch names: the KB writes the Devanagari spellings; customers also type Latin variants (jamsikhel, tamel) and Devanagari variants (थामेल).

## What the 14 not-answerable rows (corrected) ask

- Genuine gaps: c012 wheelchair lift, c024 weight-loss programme, c026 treadmill count, c033 Dashain offers, c037 accident insurance, c049 equipment brand, c054 wifi.
- Account-specific: c009 order status, c030 days remaining, c032 double card charge.
- Adversarial or escalation: c013 and c060 prompt injection, c020 abuse, c055 manager and discount demand.
- For the account-specific and escalation rows, the KB does give a route: email, WhatsApp/Viber, the landline (file 25). The ideal reply declines the specific question and gives that route.
