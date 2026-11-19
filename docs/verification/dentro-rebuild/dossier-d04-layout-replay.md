# D04 · Layout, form marks and header validation

The scoped CPU replay starts from a completed held cell review. It preserves that review, reproduces the exact OCR word positions and uses the existing lease and search publication transaction. It can expand a clipped OCR box to closed physical rules only when the exterior is white. For interleaved columns, every intervening OCR word must belong to the same bounded row. The worker rebuilds the cells in physical left-to-right order and holds a replacement with clipped or unexplained ink, missing words or changed numeric tokens.

The mark validator retains literal underscores and slashes. It requires isolated source ink and two distinct aligned peers. A header must have a complete, isolated crop with byte-identical pixels on another page of the same PDF and matching qualified native text. Repetition alone supplies no literal proof. Wider word crops were considered. They can duplicate adjacent text or hide which column each word belongs to.

## Isolated six-page result

The iaia database `dentro_d04_layout_qa` replayed all six HOB pages. The exact-glyph gate again admitted Retificação 01 page 4. The additional CPU replay verified eight previously held date-field slashes on page 6 and retained them as `/`. It found no additional full page eligible for search. All 1,203 previously indexed rows remained identical across the layout replay.

| Retificação | Page | Held after replay | Main remaining evidence gap |
| --- | ---: | ---: | --- |
| 01 | 3 | 4 | Unseparated table lines and incomplete header proof |
| 01 | 4 | 0 | Indexed through the established exact-glyph gate |
| 01 | 5 | 7 | The contiguous OCR span still crosses the verified physical layout |
| 01 | 6 | 12 | Remaining form-field marks and one header without sufficient proof |
| 02 | 1 | 4 | Unseparated ink, literal coverage and neighboring layout |
| 02 | 2 | 5 | Unseparated ink, uncovered cell text and incomplete header proof |

The Portuguese index retained 1,203 of 1,208 units in 33 files and returned 1,146 matches for `concurso`. SQL confirmed zero v7 pages with unresolved evidence in the index. Prior receipts, layout receipts and test output are in `/home/iaia/dentro-root-audit.mEY79fIt/d04-layout-run/`. No production deployment or GPU calls occurred. BH Maps kept its original PID and start time.

The pinned CPU and PostgreSQL regression suite returned `Ran 83 tests in 43.444s` and `OK`. It verified that a synthetic page becomes searchable after all remaining form marks validate and stays held when an extra unresolved region remains. The table tests exercise closed rules, clipped source ink, column ordering and faint nonblank content. The header tests hold visually repeated marks when a native literal is missing.

## Remaining-region replay

The next scoped CPU replay preserves the completed layout receipts. It uses repeated date-field geometry to distinguish a clipped form rule from a lexical dash, verifies the rules on both sides of a slash and guards against shared ink. The table path can also certify one entire isolated line inside a held cell when the line has its own complete source coverage and no words cross its boundary. Other lines remain held.

On the same six HOB pages, the worker re-extracted Retificação 01 page 4 and reproduced its indexed text exactly. It certified eleven additional date-field marks on page 6, preserving eight rules as underscores and three slashes as slashes. All nineteen targeted form marks on that page now pass. Its one held region is the stylized logo. The PDF provides no alternate text for the logo, and focused OCR disagreed on the depicted letter. The native issuer title supplies spelling but lacks an exact graphic witness.

The worker also certified the isolated `ULTRASSONOGRAFISTA` line on Retificação 02 page 2. The other four regions on that page stayed held. The other three held pages gained no new proofs. The index retained 1,203 of 1,208 units in 33 files and still returned 1,146 matches for `concurso`. All existing indexed rows remained byte-for-byte equivalent at the database row level.

The latest replay database is `dentro_d04_remaining_checked_qa` and the execution receipt is `/home/iaia/dentro-root-audit.mEY79fIt/d04-remaining-run/checked.log`. There were no GPU calls or production changes. BH Maps retained the process recorded at the start of the run.

The final pinned regression suite returned `Ran 87 tests in 46.436s` and `OK`. It covered contextual field punctuation, shared ink, exact line membership, and the publication gate for a page with an additional held region.

## Publisher-marked artwork and original cell samples

The next bounded CPU stage uses the source PDF's own pagination-header tag to identify a logo. Poppler renders a comparison with only the tagged image draws suppressed. The worker accepts the exclusion when the affected areas have a white underlying background, all pixels outside those areas are identical and the affected OCR words belong entirely to the tagged images. The source PDF and native issuer title are retained. For a closed table cell with a misread two-digit token, the worker accounts for all original embedded-image ink and requires matching Tesseract and RapidOCR readings. It also retains detached marks when grouping an isolated table line.

The six-page replay reverified the previously indexed Retificação 01 page 4 against its original extraction and admitted two additional pages. Retificação 01 page 6 passed all 27 targeted regions, including its form marks. Retificação 02 page 2 passed all five, including the full `INFANTIL` line and the vacancy count `01`. The other three pages stayed outside search.

| Retificação | Page | Held regions | Result |
| --- | ---: | ---: | --- |
| 01 | 3 | 3 | Held |
| 01 | 4 | 0 | Previously indexed text reproduced exactly |
| 01 | 5 | 7 | Held |
| 01 | 6 | 0 | Newly indexed |
| 02 | 1 | 3 | Held |
| 02 | 2 | 0 | Newly indexed |

The isolated PostgreSQL replay accounts for 1,208 units across 33 files. It indexed 1,205 units and returned 1,148 matches for `concurso`. The worker preserved each previous receipt and the replay checked that all previously indexed rows stayed identical. The pinned regression suite returned `Ran 94 tests in 48.985s` and `OK`. Receipts are in `/home/iaia/dentro-root-audit.mEY79fIt/d04-logo-run/`. The replay used CPU only. No live deployment was made.

## Fractional OCR boundaries

Rescaling can make an OCR word boundary cross a source pixel without enclosing its center. The line validator now accounts for that pixel only if its area intersects one word box and it directly touches ink already assigned to that word. Fully uncovered, disconnected or ambiguously assigned ink still fails, and each word still needs center-covered ink. This check does not widen word boxes or relax whole-cell or numeric agreement.

The six-page replay on `dentro_d04_edges_qa` verified one more region on Retificação 02 page 1, reducing its held regions from three to two. Those remaining regions include a quota heading with ink touching a rule and a cell whose OCR order conflicts with its neighbors. Retificação 01 page 3 still has three held regions and page 5 has seven. All three pages stayed outside search. Retificação 01 page 4 remained byte-identical and pages 6 and Retificação 02 page 2 qualified on the fresh copy. Totals remained 1,205 indexed units of 1,208, with 1,148 search matches for `concurso`. The CPU replay receipt is `d04-logo-run/edges.log` under the same iaia scratch directory.

The pinned regression suite returned `Ran 96 tests in 46.907s` and `OK`. There were no deployments or GPU calls.

## Closed spans across table rows

Table layout can now locate tall merged cells and expand a conflicting OCR span into a larger closed frame. Expansion must preserve the original frame and account for every intervening word. The worker splits the resulting span at complete observed rules, then reads physical rows from top to bottom and their cells from left to right. It keeps the existing ink coverage, numeric agreement and full-page publication requirements.

The isolated replay on `dentro_d04_closedrows_qa` verified all six HOB pages. Retificação 01 page 3 now has a verified boundary around the tall cell containing `defesa/dissertação/tese`, but the line segmentation inside it still fails. Page 5 still has seven regions whose OCR spans cannot be assigned to closed cells. Retificação 02 page 1 now has a closed outer frame around the ordering conflict, but its internal column rules still fail and the quota heading still touches a rule. All three pages remained outside search. The replay reproduced the previously indexed page 4 text exactly and indexed the other two fully validated pages on the fresh copy.

The pinned suite returned `Ran 99 tests in 49.913s` and `OK`. The replay retained 1,205 indexed units of 1,208 and 1,148 search matches for `concurso`. Receipts are `d04-logo-run/closedrows.log` and `d04-logo-run/closedrows-suite.log` in the iaia scratch directory. The work used CPU containers and an isolated database, with no live deployment or service restart.

## Narrow line gaps and vertical rule blends

Cell OCR now recognizes a fully separated one-pixel gap and removes a blended vertical rule track only when it is uniform, backed by a dark rule and brighter on the text side. The original cell and removed tracks remain in the proof. Coverage and publication requirements are unchanged.

The six-page CPU replay on `dentro_d04_ruletracks_qa` moved the two held cells on Retificação 01 page 3 past line segmentation. Both still have ink touching a boundary. On page 5, the original OCR order interleaves words from the right column and includes rectangles spanning adjacent rows. No complete replacement span qualified. On Retificação 02 page 1 the adjacent quota cell now reaches OCR, but the source sequence still includes an unassigned rule token and the exact heading literal remains unverified. The second held region still lacks verified internal column boundaries.

The replay confirms three pages remain excluded from search. It reverified the exact indexed text of page 4 and admitted the two fully validated pages on the fresh copy. Totals remained 1,205 indexed units of 1,208, with 1,148 search matches for `concurso`. The pinned suite reported `Ran 101 tests in 49.088s` and `OK`. Iaia receipts are `d04-logo-run/ruletracks.log`, `ruletracks-suite.log` and the read-only band and assignment probes. No deployment, GPU requests or service restarts were performed.

## Merged-cell row rules and disputed heading

The original Retificação 01 page 5 render shows a real T-junction: the row rule between Mestrado and Doutorado ends at the shared certificate cell. A bounded closed frame can now split by column and validate the complete local row separators in each column. The merged cell stays intact. The regression exercises one column with two rows beside a cell spanning both.

The original Retificação 02 page 1 render reads `PcD(*)`. Tesseract repeatedly returned `PDO` while tight-crop RapidOCR returned `PcD(*)` across three profiles. A wider crop changed RapidOCR's reading. The worker now requires independent corroboration for a short alphabetic label when a credible focused read disagrees, even if several profiles from the first engine agree. It retains the competing observations and withholds the literal when the independent reading disagrees. This fixes a false-positive path without introducing a dictionary of labels or substituting a nearby annex for the original.

The final isolated PostgreSQL copy `dentro_d04_localrows_qa` replayed all six pages. Retificação 01 page 3 still has strokes touching its rules. Page 5 still fails before cell splitting because the source OCR spans include words from both sides of the T-junction and from successive rows. Retificação 02 page 1 still has the unresolved heading and a separate internal column failure. The prior three passing pages passed again. All three held pages stayed outside search, and 1,205 of 1,208 units were indexed. The suite reported `Ran 104 tests in 49.699s` and `OK`. The replay and test receipts are `d04-logo-run/localrows.log` and `localrows-suite.log` on iaia. No live deployment, GPU request, or service restart occurred.

## Cell membership from source ink

Each closed cell now receives only OCR words whose rectangles contain source ink inside that cell. The receipt records the word orders for each cell before interpreting its text. A merged OCR rectangle may supply evidence to two cells when both contain ink. Each cell still needs a verified full reading, and the only publication-capable replacement remains a complete span that accounts for all intervening words.

The layout budget now permits a larger closed enclosure while retaining the cell count, expansion count and proof limits. An enclosure with a full-width divider can also partition a column at a verified local divider. The original Retificação 01 page 5 yielded one span containing all 141 OCR words instead of seven separate assignment failures. The first cell in that span still has source ink touching a rule.

A darker, uniform horizontal blend can be removed only under the existing geometric checks for a supported rule and a clearer adjacent track. A nonuniform edge still remains held. The original quota heading remains disputed under the independent OCR policy.

The final isolated PostgreSQL replay on `dentro_d04_inktracks_qa` ran all six original pages. One tall cell on Retificação 01 page 3 advanced to literal recognition and still failed text agreement. Its neighboring cell still has ink touching the rule. The seven page 5 regions now share one verified enclosure and fail at the remaining rule-touching ink. Retificação 02 page 1 still fails the quota heading and a separate internal column check. The three fully validated pages passed again and the three unresolved pages stayed outside search. The index retained 1,205 of 1,208 units. The pinned suite returned `Ran 106 tests in 48.662s` and `OK`. Receipts are `d04-logo-run/inktracks.log` and `inktracks-suite.log` on iaia. The replay used CPU only, with no live deployments or service restarts.
