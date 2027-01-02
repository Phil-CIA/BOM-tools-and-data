# Agent instructions: part usage, vetting and migration

These rules apply whenever an agent proposes, selects or orders an electronic part
(schematic, BOM, parts list or cart). The short version is in the owner's global Copilot
instructions. This file has the full procedure.

## Objective

Pick the best part for the design **and** keep the number of SKUs small. Almost every part
chosen ends up in inventory, so every new SKU is a long-term cost. Stocked parts are the
default, but being on hand doesn't mean a part has been vetted.

This is low-volume engineering and prototyping, not production optimization. Be pragmatic,
not exhaustive. Use a quick check for passives and a closer look for ICs, power parts and
protection parts.

## When to vet

Vet a part once, then reuse it. Part data changes slowly, so don't repeat the work.

- **Vetted part** (Part-DB tag `preferred`, or `approved-alternate` for its noted application):
  reuse it with no re-vetting. Only check its stock status (step 1).
- **Not yet vetted** (a new part, or a Part-DB part without one of those tags, such as purchase
  history or bin contents): vet it once, the first time it goes into a design (steps 2–4). Then
  propose tagging the result (section 6) so it isn't vetted again.
- **Re-vet only on a trigger** noticed during normal work: when ordering, the distributor shows
  the part as NRND or EOL, or it can't be bought; the part falls short in a design; or the owner asks.
  There's no periodic review and no re-check on every reuse.

## 1. Find candidates in Part-DB

Part-DB is read-only for agents (MCP server `partdb`). If it can't be reached (Docker not
running), say so. Don't skip the check.

1. Search by manufacturer part number and by supplier SKU (`search_parts`; set
   `supplierPartNr` for an LCSC, DigiKey or Mouser number).
2. For resistors and capacitors, also search the stock bins. These are separate entries named like
   `10 kΩ resistor 0805 (generic)`. Use a regex on the name, e.g. `^10 ?k.*0805`,
   `^100 ?nF.*0805`.
3. For other parts, search by function and value.
4. Use `get_part_details` to get the quantity, location and tags.

Stock status rules:

- An unknown quantity isn't stock, and neither is purchase history.
- A bin's "preferred part" is the owner's chosen standard, not verified contents. Match bins by
  value and package. For capacitors, also require the recorded voltage and dielectric. For
  tolerance-critical resistors, require a recorded tolerance.
- Specs on a bin line that start with "From purchase history" are the lowest rating ever bought.
  They can be used to match a bin, but say where the spec came from in the report.
- Don't merge or assume identity between a manufacturer part number and a similar one.
- A missing count means "order more", not "pick a different part".

## 2. Pass/fail checks

Only true requirements are pass/fail:

- electrical specs (with derating), package and pinout
- lifecycle: not EOL or NRND

Everything else goes into the weighted comparison below.

## 3. Weighted comparison

Rate each candidate that passes on each factor: 0 (poor), 1 (OK) or 2 (good). Cite the evidence
for each rating. Score = Σ(weight × rating ÷ 2), out of 100.

| Factor | Weight | 2 (good) | 1 (OK) | 0 (poor) |
|---|---|---|---|---|
| Price at the buy quantity | 35 | Within 10% of the cheapest | 10–25% above the cheapest | More than 25% above |
| SKU consolidation | 25 | Reuses a Part-DB part, or one part covers several needs | Standard value or rating likely to be reused | One-off |
| Availability | 20 | Buyable now at the buy quantity from 2 or more of LCSC, DigiKey and Mouser | Buyable from one source, or a short stated lead time | Not buyable at the buy quantity, long lead time, or allocation |
| Popularity | 15 | 3–4 of the proxies below | 1–2 proxies | None |
| US manufacturer | 5 | US-based manufacturer | — | Other |

- **Buy quantity:** 100 for passives, 10 for ICs and other parts. Compare prices at that quantity.
- **Availability** means you can get the part when you need it, from more than one source.
  It doesn't mean stock quantity. A large stock count is supporting evidence that the
  part won't run out soon, but a modest stock at several distributors still counts as good.
- **Popularity proxies:** mainstream parts tend to be reliable and cheap, but popularity is partly
  subjective, so grade it with these:
  1. a pin-compatible second source from another manufacturer
  2. JLCPCB/LCSC "Basic" part, or a widely used Extended part
  3. carried by all three of LCSC, DigiKey and Mouser
  4. a long production history (several years on the market)
- US manufacturer is a preference about the manufacturer, not a claim about where the part is made.
- The score ranks the options and shows the trade-offs. Don't treat it as exact. An agent may
  override it with a stated reason. Low availability or popularity lowers the score and should be flagged as a
  risk (for example "single source"), but it doesn't rule a part out.

## 4. Keep or switch

This applies only while vetting a part that isn't vetted yet, or when a re-vet trigger has fired.
When a Part-DB part (stocked or bought before) passes, it's the default. It usually wins the comparison
anyway because it scores 2 on SKU consolidation. Recommend switching only if one of these is true:

- (a) it fails a requirement
- (b) its availability risk is material: it's NRND or EOL, or it scores 0 on availability
- (c) the best alternative is at least 25% cheaper at the buy quantity, or has a spec gain that
  matters for this design

A higher popularity score alone isn't a reason to switch.

## 5. Consolidation guidance

- Prefer standard values: E12 for general use, E24/E96 only when the circuit needs them.
- For R/C values, use the bin's preferred part as the standard rating and dielectric for that
  value and package.
- Over-spec to reuse an existing SKU (higher voltage, X7R instead of X5R, 1% instead of 5%, higher
  current) when the package and footprint are unchanged and the price stays within the 25%
  band. Don't over-spec when it changes the footprint, or when the higher rating changes behavior that
  matters (e.g. MLCC DC-bias capacitance, MOSFET gate charge).

## 6. Recording the result and migration

After vetting, agents can't edit Part-DB, so they output a **proposed change list** and the
owner applies it. This record is what stops a part from being vetted again.

| Part | Change | Reason |
|---|---|---|
| Vetted part kept (MPN) | Add tag `preferred` | Vetted for this design; no better option found |
| New part (MPN, SKUs) | Add tag `preferred` | e.g. 35% cheaper at 100 pcs, same footprint |
| Old part (MPN) | Add tag `avoid-new-designs` | Superseded by the new part |
| Alternate (MPN) | Add tag `approved-alternate`, note the application | Drop-in for this application only |

- Old stock isn't scrapped. It's used up in prototypes and repairs until it's gone.
- Create the tags in Part-DB the first time they're needed. They don't exist yet.
- Ranking by tag: `preferred` is the default, `approved-alternate` only for its noted application,
  and `avoid-new-designs` only for prototypes and repairs while stock lasts.
- Stock is counted when a part is added or used, not as a separate counting pass.

## 7. Report format

One line per BOM line:

| BOM line | Stock status | Recommendation | Reason |
|---|---|---|---|

- **Stock status:** Have (quantity, location) · In a bin, count unknown · Bought before ·
  Not found.
- **Recommendation:** Use stocked · Order more of stocked · New part (no Part-DB part fits) ·
  Migrate to X.
- **Reason:** one line giving price at the buy quantity, availability, lifecycle, and any risk flag or
  spec source. For an already vetted part, just write "vetted (`preferred`)".

For ICs, power parts and protection parts that are being vetted, add a short score table for the top 2–3 candidates.

## Worked examples

These use illustrative numbers, not real quotes.

**Keep a stocked part.** You need a 10 kΩ 0805 resistor. The bin `10 kΩ resistor 0805 (generic)` has
located stock. An alternative is 5% cheaper. That's below the 25% threshold, so: *Have · Use stocked*.

**Switch at 25% or more savings.** You need a 3.3 V LDO, and Part-DB has one bought before with no count. An
Active, pin-compatible alternative is 40% cheaper at 10 pcs and in stock at all three
distributors. That meets (c), so: *Bought before · Migrate to X*, plus a change list (new part
`preferred`, old part `avoid-new-designs`).

**A less popular part still wins.** You need a new part, and no Part-DB part fits.

| Candidate | Price | Consolidation | Availability | Popularity | US | Score |
|---|---|---|---|---|---|---|
| A: cheapest, also covers another need on this board, LCSC and DigiKey only | 2 | 2 | 2 | 0 | 0 | 80 |
| B: popular, second-sourced, US maker, 30% more expensive, one-off | 0 | 0 | 2 | 2 | 2 | 40 |

A wins on price and consolidation. The report should note its low popularity (no second source).
