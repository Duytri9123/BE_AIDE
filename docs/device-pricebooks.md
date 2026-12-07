# Device price books

## Dealer PDFs and drawing review

The dedicated equipment pricebook displays PDF prices and the VAT evidence
associated with each source. The active CHINT dealer PDF supplies 607 priced
rows. The earlier 160-row DIKA edition is archived. The LS list applies from
1 October 2026 and excludes VAT without specifying a rate.
[The November review](dealer-pricebook-cad-review-2026-11-28.json) records the
source evidence, reconciliation counts and DWG inventory.

Archived wire pricebooks for CADIVI, DAPHACO and LION remain available to the
data layer. The equipment pricebook excludes cable, hand-tool and pneumatic
categories. A replacement's expected count comes from the selected PDF.
The importer verifies the price counts and values page by page and archives
the previous manufacturer rows before replacement. The
[November 30 audit](equipment-pdf-replacement-2026-11-30.json) records these counts and books
awaiting reconciliation.
[The follow-up audit](equipment-pdf-followup-2026-11-30.json) records the ABB
row completion and the TECO, Mennekes and multi-brand Mun Hean imports.
[The December 7 review](equipment-pdf-index-2026-12-07.md) records the 50 dealer
entries, the subsequent ABB recount and the four brands in the Meikosha scan.

The corresponding price rows expose reviewed reference drawings for eight
Himel HBSM models, four Mikro ZCT models and four LightStar KBC models. Drawing
insertion requires confirmed units and placement anchors. Page 13 of the
selected LightStar 2022 PDF documents the 10% VAT excluded from its transformer
prices.

## ABB selected source reviewed on 2026-11-27

The 2026-11-28 user correction restricts ABB to this PDF alone. Run
`scripts/enforce_abb_selected_source.py` to archive and remove historical ABB
seller/catalogue enrichment, duplicate completion rows and unrelated documents.
`app/data/abb_selected_source_policy.json` limits publication to the 38 compatible
CAD profiles and their 441 explicitly reviewed price-row references. Other ABB
library records are removed from the active SQLite/export and hidden at their
source profiles. The original records are retained in the local dated backup.
The policy also blocks old snapshots/direct asset routes from restoring them.

Retained drawings are family references: the selected PDF does not verify their
installation dimensions. Shared specifications are restricted to values identical
in the linked PDF rows; other manufacturers, external technical facts and fixed
ratings from CAD labels cannot enrich them. Automatic CAD projection/insertion
is disabled for these references. No arbitrary resizing or redrawing is performed.
The detail viewer labels them as references. Other manufacturers are preserved.

The user-selected ABB Vietnam 2026 book has 218 pages and SHA-256
`9b7c551100d713cd945b0485efeb207387bb547e49de979ae4b8232bc9c62f05`.
`scripts/complete_abb_selected_pricebook.py <PDF path>` verifies the original
4,437 order-code and price pairs and adds 93 separately printed rows, for
4,530 active prices. The per-page audit includes the VEM4 accessory under a
merged ordering-code cell on page 108. The additional rows include accessories with repeated
ordering codes and PSE rows for heavy-duty configurations. Nine previously imported records on
pages 123–124 are weights in kg, not prices, and are quarantined in the validation
report. Prices exclude VAT; an effective date is not asserted. ABB's authority
policy excludes duplicate historical/seller rows with conflicting VAT labels.
Other manufacturers are preserved.

There are 445 rows with reviewed product-family/pole photographs from the PDF.
Unrelated generic breaker/contactor placeholders are removed. Images do not
establish exact ordering-code identity or mounting dimensions. The MCB tables
on pages 144–148 have their printed models, pole counts and currents normalized.

Run `scripts/reconcile_abb_pricebook_cad.py` after refreshing prices. It binds
441 price rows to 38 existing family CAD profiles with configuration digests,
checks 204 DXF/preview files, and checks every linked row through the detail
service. The other 4,089 rows have no reviewed CAD association. These are existing
family references, not newly downloaded manufacturer CAD or exact SKU approval.
Product photographs must never be converted into installation CAD.
`app/data/abb_selected_pricebook_validation.json` records exclusions, images,
asset hashes, associations and detail checks. Source PDF is stored locally as
`storage/catalog-pricebooks/abb-2026.pdf` and is not committed.

The customer page `/device-catalog` is labelled **Bảng giá**. Software
subscriptions at `/pricing` are labelled **Gói dịch vụ**.

## Identity and provenance

`item_name` (Tên hàng) identifies a model inside its manufacturer. A model can
have multiple rated-current ranges, voltages, prices and source offers.
`model_key` combines manufacturer and item name; variant `id` values identify
individual source rows and must not replace the model identity or collapse
different configurations.

Price books are independent of the equipment/CAD library. The catalog endpoint
does not import the library's internal prices into the price-book page.
`equipment_catalog_id` is nullable on each price row. Explicit reviewed links
in `app/data/pricebook_library_links.json` implement one library device to many
price rows; a price row can reference only one device. Publish links only after
the complete data review, with exact model/configuration evidence. A family CAD
match or similar name alone is insufficient. `pricebook_library_links.py` validates
the references and returns the existing complete library record to future drawing
consumers. No automatic linking or drawing-library import occurs during ingestion.

The user-supplied `catalog_data.json` has 1,498 technical reference rows. Run
`scripts/import_catalog_reference.py <JSON path>` to stage them separately in
`app/data/catalog_reference_candidates.json`. These retain dimensions, electrical
ratings and mounting information but do not publish the unprovenanced `g` price,
create library devices or mark dimensions ready for drawing. Even `_verified`
requires manufacturer evidence before approval. After review, use available CAD
from the linked library record; without CAD, drawing must use verified dimension
and mounting specifications. Missing dimensions must not be guessed.

The read-only API returns public commercial information, never the editor's
email or filesystem paths. PDF price-list amounts, seller prices and admin
prices retain separate source labels. Unknown VAT and effective dates remain
unknown; a document's posting/update date is not an effective date.

Customer API responses now use `customer_catalog_page` as an explicit allowlist.
Supplier URLs, labels, document lists, source pages, provenance notes and internal
library associations remain server-side. Public row/book identifiers are opaque.
Source PDF downloads require an administrator, even if the customer knows a URL.
The customer UI exposes neither source links nor PDF/document controls.

The customer's revised cabinet-equipment scope is exactly the 32 makers in
`customer_manufacturers.py`. This overrides the earlier broad discovery list
for the price-book browser. Documents, historical supplier rows, web offers and
admin prices cannot add another maker back into the public dropdown or results.
Historical source records remain internal. Membership is not approval of a SKU,
price, country, certificate or marketing quality claim. Requested manufacturers
without verified prices stay visible with zero price rows. Aliases collapse
Idec Izumi/IDEC, Mitsubishi, EPCOS/TDK and the other supplied names into one identity.

The price-book browser now follows the library's three-panel navigation:
manufacturer/category scope, model list, then prices and specifications. All
device rows remain visible as one grouped table until a specific model is chosen.
Selecting a model reads all returned configurations for its exact model key.
Changing scope clears the selected model; stale detail responses cannot overwrite
another selection. Customer manufacturer dropdowns and top brand tabs are removed.

Additional source reviews cover all 32 requested manufacturers, with findings in
the INTERNAL `app/data/catalog_coverage_review.json`. This is not sent to customers.
`scripts/discover_scoped_pricebooks.py` finds observed links in seven supplier
indexes; `scripts/review_catalog_sources.py` checks an external candidate for each
manufacturer. Fetched documents are candidates, not approved price rows. Quotation-
only products, unsupported currencies, historical editions and ambiguous supplier
identities remain pending; complete market-wide coverage is explicitly false.

`scripts/import_mitsubishi_pricebook.py` imports 3,026 explicit model/material/
numeric-price rows from the June-2026 workbook's 21 sheets. All numeric prices are
kept, including repeated model names with distinct material/configuration rows.
MCB India says "Please contact"; MV Relays has no price column: neither is assigned
a price. The posting date does not establish an effective date; VAT stays unknown.
The stored headers include rated current, poles and local Icu/voltage conditions,
without arbitrary forward-fill of row specifications.

`scripts/refresh_additional_seller_prices.py` reads eight observed Etinco collection
pages. It imports explicit SKU-before-pipe product titles and one live VND amount,
excluding crossed prices, ranges and "Liên hệ". The initial snapshot has 108 priced
rows in five manufacturers; other fetched collections have no eligible price row.
The original bounded seller importer also checks the observed Yaskawa collection.
These are partial seller snapshots, not manufacturer-wide price books. Dimensions
and CAD associations are not inferred from selling prices or a similar name.

The portfolio registry has 31 manufacturers with category evidence as of
2026-10-13, including newly reviewed TECO, WAGO, Delta, Socomec, Crouzet,
Littelfuse, Rittal and Samwha. Discovered names are not equivalent to verified
categories or available price rows. No prices are fabricated for these makers.

Run `scripts/enrich_verified_pricebook_specs.py` after reimporting a price book.
It classifies only established LS Metasol/Susol model families into standard/
premium lines, preserving LS Electric as the manufacturer. Unknown LS families
remain unclassified. The CHINT European March-2026 drawing was visually reviewed
for NXB-63 C-curve 6kA variants: 36 price rows receive verified nominal envelope
dimensions, installation and electrical details. NXB-63H/10kA and other similar
names are excluded. Dimensions alone do not establish a library CAD association.
The Metasol technical manual's pages 8–9 also verify 22 exact LS c-series rows.
The displayed overall depth includes the handle envelope (dimension d); body
and casing depths c1/c2 are kept separate so drawing consumers do not confuse
installation clearance with the body dimensions in the unverified reference JSON.
Internal evidence URLs are retained in the raw dataset and excluded from customer
responses. Price freshness means the latest dated revision actually checked,
not an assertion that every manufacturer has a complete current price book.
LA63N is assigned to the customer's standard segment; LA63H/LA63L to the premium
segment, after cross-checking their actual model/rating combinations against the
external April-2026 LS book. These L-series labels are not called Metasol/Susol.
Prices retain the later effective October-2026 revision already imported; an
older April price is not allowed to replace a newer October price.

## Sources checked on 2026-10-13

- User-supplied LS price book, effective 2026-10-01: 517 price rows across all
  eight pages. Prices exclude VAT. Each page's imported price multiset was
  checked against the original PDF.
- CHINT 2026 price book from the DGP article's public Drive link: explicit
  model/material-code/VND-price sequences, with source page and VAT status.
  `-` material codes are retained for models whose source does not provide one.
  Native PDF header/row geometry adds poles, rated current and breaking capacity;
  packing quantity (SL/Thùng) is intentionally excluded from customer columns.
- Hyundai book hosted by Điện Sài Gòn, effective 2026-04-20: 79 protection-device
  rows from the five-column tables on pages 2, 3 and 6 of 11. This is partial
  coverage, not the entire manufacturer's book. VAT is excluded. Merged cells
  are resolved only through actual source cell boundaries, never by arbitrary
  forward-filling. Import with `scripts/import_hyundai_pricebook.py <PDF path>`.
- Seller offers from Cơ Điện Hải Âu: exact product pages, VND only, current sale
  price rather than crossed-out original price. Ranges are not single prices.
- DGP's 152 source documents were discovered through its five pagination links.
  Older documents remain references. The inspected ABB PDF contains switches
  and sockets; the Hager PDF largely contains image pages and is not asserted
  to have verified product prices.

## Refresh and import

The user-selected LS PDF was rechecked on 2026-11-06. Its SHA-256 is
`e9dd7a85f3a37aa09f2ad77588b00a9c736392b178f22eac33698f59dfdfe5c1`, matching
the stored October book. All 517 prices match the eight source-page price
multisets (67, 52, 71, 64, 56, 52, 81, 74 rows), effective 2026-10-01 and
excluding VAT. Printed table columns/cells are retained. Reviewed technical
metadata remains separate from the printed price columns. Accessory sub-blocks
embedded in breaker/contactor grids are classified as accessories rather than
whole breakers/contactors.

`app/data/pricebook_authorities.json` makes this the exclusive public LS book.
The catalog browser, price-row detail and automatic takeoff pricing exclude LS
seller offers, older references and custom rows outside its reviewed row IDs
and source hash. Historical technical/source data is retained internally;
other manufacturers' prices and CAD metadata are preserved. The LS importer
now replaces only LS rows, preserving other manufacturers and same-source
reviewed configuration metadata when importing the identical PDF again.

`reconcile_ls_selected_pricebook.py` removes superseded LS row options from
managed CAD profiles and their published overlay, then rebuilds the LS display.
The initial reconciliation removed 565 obsolete reference options across 124
profiles. `supplement_ls_pricebook_20261106.py` adds 27 catalogue-derived DXF
views across 12 profiles for 40 previously uncovered LA63N/H/L, LA125H, LB63N
and AX/AL/SHT price rows. Complete, independently illustrated pole fronts are
selected; single-pole end views are not copied into multi-pole bodies. These
dimension-calibrated catalogue drawings remain partial references, with
automatic insertion disabled.

Current LS coverage is 413/517 rows linked: 348 have a complete six-view
reference and 65 have partial CAD/reference views. The other 104 rows retain
their correct prices but have no reviewed compatible CAD link (74 accessories,
13 SPD, 7 MCCB, 7 ELCB, 2 contactors, 1 meter). A whole breaker/assembly is not
substituted for an accessory. `app/data/ls_selected_pricebook_validation.json`
lists every row and records the PDF parity, publication-scope and 903 linked
view-asset checks. All 27 new preview/download routes passed. This is not full
CAD coverage of the 517-row book.

Run `scripts/refresh_web_catalog.py` to update the bounded seller source set.
Failed sources keep their previous offers and original check dates. The script
atomically replaces `app/data/web_catalog_offers.json` only after successful
reads. It does not affect automatic takeoff price resolution.

Run `scripts/import_ls_pricebook.py <PDF path>` or
`scripts/import_chint_pricebook.py <PDF path>` for the respective validated
layouts. These are layout-specific importers, not a universal PDF parser.
Review source identity, dates, page totals and sample rows before publishing a
new document revision. Do not silently apply them to another manufacturer's PDF.

The browser datasets are `app/data/supplier_pricebooks.json`,
`app/data/web_catalog_offers.json` and `app/data/catalog_documents.json`.
They are intentionally versioned public catalog data; do not include secrets or
customer project information in them.

To serve local PDF downloads after deployment, provision the two source files as
`storage/catalog-pricebooks/ls-2026-10-01.pdf` and
`storage/catalog-pricebooks/chint-2026.pdf`. Source PDFs are not committed to Git.
The document endpoint uses a fixed allowlist and authenticated access.

`import_invt_pricebook.py` imports 102 complete model/kW/HP/current/price
sequences from the observed three-page Vietnamese INVT supplier PDF. Incomplete
sequences are omitted; source current and power values are not corrected or
inferred. Upload-folder dates do not establish the price effective date or VAT.
The completed internal review currently counts 5,297 eligible public price rows
across 14 manufacturers; 18 requested manufacturers have no approved numeric
price row. This is not complete price coverage for all 32 makers.


## Takeoff and quotation price-row associations

Takeoff now compares every extracted device and observed accessory with the same
published rows as `/device-catalog`. `pricebook_match` persists the opaque
`price_row_id`, match status and configuration choices on the extracted device.
A complete code or uniquely identified model/configuration within the observed
manufacturer can match. Generic technical matches stay `needs_selection`;
missing rows stay `not_found`. Multiple offers are not resolved by arbitrarily
choosing a price.

The product-selection UI retains the selected price-row ID. Quotation generation
revalidates it against published data and the device parameters, reads the current
server-side amount, and keeps the ID on the quotation row. It does not trust a
client price or share a unit price by SKU across different configurations. Changes
to the effective specification invalidate the original price association.
`/device-catalog?price_row_id=<opaque-id>` opens the linked row for inspection.

Commercial association does not approve CAD geometry. `equipment_catalog_id`
remains an explicitly verified CAD link; `cad_price_option_id` is only a model/pole
browsing association and must not authorize insertion.

The initial 2026-11-05 update in `scripts/link_chint_dika_cad.py` reviewed 36 DIKA June-2026
rows against 15 existing identified CHINT CAD profiles: NXB-63 1/2/3P, NXC with
220VAC coils, NXR-38/100 and NXR-630 up to 400A, NXM-250S/1600S 3P and XJ3-G.
Old DGP source-row IDs are retained as historical references. New browsing links
bind the current source configuration digest, device model and pole count;
changed specifications fail closed. No price or exact-SKU insertion approval is
changed. Unidentified poles, NXC 380VAC, NXR-630 315–630A and NP2 head variants
are excluded. The script updates both the published information overlay and the
existing browser snapshot without rescanning unchanged CAD geometry.

The same day's subsequent user instruction accepts GPT-reviewed compatible
geometry rather than literal equality of every nameplate character. Review now
compares product family, pole count, actual envelope, mounting and terminal
layout. A suffix or coil-voltage difference alone does not exclude the drawing;
electrical equivalence and exact SKU insertion approval are still not asserted.
`scripts/supplement_chint_native2d.py` adds 12 profiles and 23 reviewed projections
from manufacturer DWGs and existing source-backed NXM front outlines. NXB-63H
2/3/4P geometry is accepted for NXB-63 browsing after mechanical review, keeping
the actual source envelope and the original 6kA price-row ratings. The 4P CAD
has extra depth relative to the nominal table; its actual outline is retained.
NXC coil variants use the manufacturer's common dimensional families, including
40–65, 120–225, 265–400 and 500–630. The 120–225 sheet has no front view, so only
its existing rear, side and top views are published. NXM front outlines have
three visually confirmed terminal positions and frame dimensions corroborated
by manufacturer catalog pages 27–28; no missing depth or other view is invented.

The 2026-11-05 audit checked all 160 current CHINT rows: 76 had
usable linked CAD and 84 remained pending. The internal per-row reasons are in
`app/data/chint_cad_coverage_review.json`, and projection provenance is retained
in `app/data/chint_native2d_review.json` and each managed view's evidence file.

The 2026-11-06 continuation adds 77 of those 84 pending rows through 56 profiles
and 92 views. Coverage is now 153/160 rows. Native NDK/control-device projections,
manufacturer catalogue vectors, and explicitly labelled dimension-based
mounting/envelope outlines are kept distinct in each view's evidence. Catalogue
artwork is calibrated to printed dimensions and remains a schematic cabinet
reference. An available link does not imply a full manufacturer CAD model.
NXZM has mounting-envelope/centre references; AC30-103 has its documented front
envelope without aperture details. NXB-125 1P/3P and the high-current NXR-630
configuration expose only the verified side view, avoiding copied terminals
from a different pole count or terminal pitch. NXM-1250H uses a front envelope
corroborated by the manufacturer's shared 1250/1600 dimensional table.

Before the final accessory continuation, seven rows remained pending: AX-3X/11, AX-3X/22, AX-3C/11, MI-5, MI-6, MI-7 and
AC30-124. The reviewed accessory tables establish compatible contactor families
but do not establish the standalone AX/MI mounting/linkage geometry. The
reviewed AC30 sheet does not establish the 124 universal-aperture variant.
These are missing mechanical evidence, not exclusions based on nameplate text.
The four continuation scripts are `supplement_chint_control.py`,
`supplement_chint_catalog_views.py`, `supplement_chint_protection.py` and
`supplement_chint_sockets.py`. Their corresponding `app/data/chint_*_cad_review.json`
reports retain exact row associations. `app/data/chint_remaining_validation.json`
records production-builder, public-preview/download and changed-configuration
checks. Prices and electrical specifications are preserved.

The subsequent `supplement_chint_accessories.py` continuation adds six profiles
and 22 views for these seven rows. CHINT Korea supplies native AX DWGs: /11 uses
the documented two-contact-group housing, /22 the four-group housing, and
AX-3C/11 its own side-mounted housing. Actual native dimensions are retained,
including small differences from printed maximum dimensions and older manuals.
CHINT Kazakhstan supplies simplified NC1 interlock STEP bodies under the MI-5/6/7
download entry. The manufacturer's regional fit tables map those NC1 families
to MI-5, MI-6 and MI-7; six orthographic visible-edge projections are retained
per body. The large source is 89 mm deep and is not stretched to the 90 mm
nominal value. These simplified models do not certify moving linkage details.

AC30-124 receives only a labelled **planning envelope**, 36×80 mm, inferred from
the manufacturer's documented AC30 three-pin DIN-rail family. It reserves
space; it is not a manufacturer-confirmed exact AC30-124 body, aperture, latch
or terminal drawing. Its source evidence and coverage report preserve that
limitation. This is the user-authorized compatible-family geometry judgement,
not an exact-SKU CAD approval. The new envelope view label is explicitly
recognized by the public view-health checks.

All 160 rows now have a CAD or geometry-reference link: 159 have reviewed
device-geometry references and AC30-124 has the conservative family planning
envelope only. The complete 84-row continuation comprises 62 profiles and 114
views. `chint_accessory_cad_review.json` records the final seven links, and the
coverage audit identifies the AC30-124 limitation separately. Exact detailed
AC30-124 geometry remains unconfirmed.

The full recheck covers all 160 rows, 89 linked profiles and 203 linked views,
including the CAD that preceded the 84-row continuation. It verifies every
DXF's millimetre units and structure, every preview/download route, and all
price-row detail responses. By strongest available evidence per row, 101 rows
use source CAD/projections, 41 calibrated catalogue drawings, 3 simplified
native bodies, 14 documented dimension outlines and 1 inferred family planning
envelope. Only 64 rows currently expose front, side and top together; 30 have
no front projection. Link coverage must not be described as complete detailed
CAD coverage. Results are in `app/data/chint_full_completeness_recheck.json`.

This recheck also found and fixed loss of reviewed row associations during
complementary-view merging. Deduplicating by brand/model alone discarded
different NXB-63 price configurations and historical/current source rows.
Merging now preserves source-row identity and configuration digest. The
production rebuild retains all current links, and a regression check confirms
that five reviewed configurations and an older same-model reference survive
front/side merging while a changed pole configuration is rejected.

## LS October book: continued geometry review, 2026-11-06

The selected `ls-2026-10-01.pdf` remains the sole published LS price source:
517 rows across eight pages, SHA256
`e9dd7a85f3a37aa09f2ad77588b00a9c736392b178f22eac33698f59dfdfe5c1`.
The continuation preserves every price configuration digest, all non-LS prices,
and all 810 non-LS CAD display profiles and their published metadata.

The additional review links 46 of the previously unlinked 104 rows, bringing
reference coverage from 413 to 459/517. Manufacturer drawings support the
BK10S–40S-T2 pole variants, GIMAC-115P, ABS-FMU, ABS202c common case,
EBN two-pole mounting bodies, branch breakers, DC contactor bodies, MW steel
enclosure, and the LA MMS accessory family. DH/EH front-plate envelopes and
MOP-M1–M6 front envelopes are explicitly dimension-based references. The
covered BS32c option supplies its shared base-body envelope only, excluding
unverified cover clearance. MC150a DC retains the documented common body
and rear mount, without substituting the standard auxiliary-terminal front
for the quote's 1a1b configuration. LA family mating variants still require
host selection. These references do not authorize automatic placement or
manufacture.

All main-device rows now have some CAD/geometry reference, but 58 accessory
rows remain without independently supported geometry. Installation pictures
and whole-breaker/contactor assemblies are not published as standalone
accessory CAD. In particular, internal releases/switches, insulation barriers,
some interlocks, ACB accessories, spreaders, and remaining rotary/motor
operators need separate dimensioned drawings or native CAD. A misleading
BK10–40S download containing a TS250 breaker was rejected. Conflicting older
32KGR dimensions were superseded by the manufacturer's dedicated branch
catalogue. PDF extraction settings were visually checked to retain complete
body paths, rather than publishing views with missing internal lines.

`app/data/ls_complete_search_validation.json` records the complete recheck:
517 exact prices, 459 linked rows, 348 rows with complete six-view coverage,
111 partial references, 974 healthy linked view assets, and 98 tested
preview/DXF route pairs. `ls_remaining_source_review.json` records downloaded
source hashes, limitations, the 46 additions and all 58 pending accessories.
Do not describe link coverage as complete detailed CAD coverage. The
`complete_ls_remaining_geometry.py`, `complete_ls_family_geometry.py`, and
`complete_ls_branch_geometry.py` publishers must run sequentially because
they update shared display and health indexes.

## Himel supplied June 2026 pricebook

`scripts/import_himel_pricebook.py` imports 549 visually reviewed model/price
pairs from PDF pages 4-25. The 26-page scanned source and hash-bound OCR review
are retained under `storage/catalog-pricebooks/himel-2026-06*`. Importing requires
all 22 product pages and a reviewed entry for every accepted row. Source prices
include VAT; the cover does not specify a tax rate or an exact effective date.
These rows explicitly use `gross_list`, retain the PDF amounts, and display an
inclusive-VAT column. Other books retain the existing net-price policy.

Two existing Himel SPD profiles now offer catalog reference prices: HDY3N406
at VND 1,558,000 and HDY3N806 at VND 2,903,000, both including VAT. Their CAD
labels differ from the ordering codes. `cad_link_scope=catalog_reference_only`
keeps these choices out of matching-CAD and automatic projection results.
The original DXF hashes and insertion permissions are preserved.

The PDF repeats HLAY711ZS42 with the same price, and HAVSP4T0110P at 11 kW and
110 kW with different prices. Distinct source rows remain distinct; the latter
rows carry a visible ordering-code notice rather than an invented correction.
`app/data/himel_pricebook_review.json` records coverage and limitations;
`app/data/himel_pricebook_validation.json` records the publication checks.
