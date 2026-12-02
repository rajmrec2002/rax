# Changes

## 3.6.0 – SIP read by code, mini diagram redrawn

* **New: the SIP is read with image processing and OCR (`movements/sip_scan.py`), not AI.** It
  works on scanned and CAD SIPs.
  * **Preparation:** the page is rendered at full resolution and straightened on its longest rule.
  * **Chainage strip:** read as rotated text lines. Values and names are paired by position;
    crowded ticks get a second, narrow read.
  * **Running lines:** found as thick strokes. Joints are short ticks standing out on both sides
    of a line; ticks at LC gates, bridges and line ends are not joints.
  * **Track names:** read on the layout and in narrow bands along each line, and checked against
    the point inside each track section.
  * **Points and crossovers:** pairs from the CH table; each end's line and the lean of a crossover
    from the ink along its diagonal.
  * **Signals:** the symbol piece whose leader touches a line gives the signal's line; the straight
    rear post (or the flat side of a shunt quadrant) gives the way it reads.
  * **Route arrows:** give the lines each signal leads onto and the calling-on signals. Dwarf
    shunts that start nothing are stop boards.
  * **Tables:** found by their rules and read cell by cell. Overlap tracks and points are worked
    out on the layout from the signal to the end named in the table.
  * **Checks:** everything not read or not agreeing with the SIP's gear table is listed.
    `STN_SIP_check.png` draws what was read over the SIP.
* **The clean diagram is now drawn like a mini diagram:**
  * every joint, point and signal kept in order, with room for its label;
  * approaches shortened;
  * right-reading signals above the line, left-reading below, calling-on on the post of its main
    signal;
  * shunt signals as quadrants, stop boards as squares.
* **Checked on a real four-line station's scanned SIP:** the same movements, pairs and largest sets
  as worked out by hand from the drawing.
* **Removed:** reading the SIP with Claude (3.5.0) and the `ai` extra.
* **New `sip` extra:** opencv-python-headless, pytesseract, pypdfium2. Servers install it, and
  `setup.sh` offers to install the Tesseract program; the server .deb depends on `tesseract-ocr`.
  Without Tesseract the SIP choice says what to install, and the other choices work as before.
* Distant and gate signals are no longer moved to the nearest joint.

## 3.5.0 – Movements: station model, every movement and which can run together

* **New: "Movements" tab on the server web page** (`/movements`) and the `rax-movements` command.
  From a station's drawing they build a **station model** and work out every movement, and which
  pairs of movements can run at the same time.
  * **The station model:** lines, track circuits, points and crossovers, signals with the way they
    read, stop boards, chainage, SIP overlaps, route arrows and the CH table, in one JSON format
    (`movements/model.py`).
  * **Three ways to build it:**
    * a vector **mini diagram** (the S-99 reader), with the chainage from a GR_NO / GR_CH file;
    * a **corrected model JSON** from an earlier run;
    * a **scanned SIP read by Claude**. This is optional and off unless the server owner sets
      `RAX_SIP_AI=1` and gives an Anthropic API key, because it sends the drawing to Anthropic's
      API. It needs `pip install "rax-logic[ai]"`. The drawing is rendered at full resolution
      and sent as tiles. The answer is constrained to the model's JSON schema and checked before
      use, and the prompt is `movements/sip_prompt.md`.
  * **Movements:** taken from every signal in the direction it reads, with these rules:
    * facing points are taken both ways and trailing points must lie for the line;
    * no running into dead ends, and no crossing to another line and back;
    * train routes may leave into a block section only where the line's traffic runs that way;
    * shunt routes end at a signal or a stop board, and stop boards start nothing;
    * where the model has route arrows, a movement onto a line they do not name is left out.
  * **Pairs:**
    * conflict, with the reasons: same post, points N v R in route or overlap, shared track
      circuit, a route over the other's overlap, the same overlap, or the same block section;
    * run-through: one train;
    * simultaneous: two trains.

    Alternative overlaps (OV1 / OV2) are kept as alternatives, and the overlap a pair needs is
    named. The largest sets that can all run together are found, for all movements and for trains
    only.
  * **Outputs:**
    * `*_CH.csv`, which loads as the dispensation app's chainage file;
    * `*_draft_TOC.xlsx`, with the route and overlap columns in the app's TOC format and marked
      draft;
    * `*_movements.xlsx`: summary, movements, colour matrix, pairs, largest sets, signals, points,
      tracks, chainage;
    * `*_diagram.svg`, a clean diagram with chainage;
    * `*_model.json` and `*_results.json`.
* Checked on a real four-line station (mini diagram plus its SIP's chainage, overlaps and stop
  boards): the same movements, pairs and largest sets as worked out by hand. Station drawings are
  not in the repository; the tests use made-up stations only.
* Mini diagram reader: no longer stops on a signal over a line with no track circuits.
* Dispensation jobs, the desktop app and the command-line client are unchanged.

## 3.4.0 – S-99 bindings from the contact sheet and the mini diagram

* **New: "S-99 Bindings" tab on the server web page** (`/bindings`), next to
  Dispensation, and the `rax-bindings` command. They tie each data-logger bit to
  a gear and an IRS: S: 99 relay role, so a fault board can raise faults from
  the bits (through the logger API) instead of reading fault-message text.
  * Upload the contact sheet: the fault generator workbook (.xlsx), its
    All_Raw_Contacts sheet as .csv, or one logger's list. Its locations and
    loggers are listed to choose from. Columns are found by header text.
  * Upload the station's mini diagram / SIP (vector PDF). Lines, track
    circuits and their order, points and crossovers, signals (which way they
    read, track in rear, first and second track ahead), the CH table and the
    routes (with points normal / reverse) are read from the drawing. Nothing
    depends on paper size or scale.
  * Each binding is EXACT, INFERRED or ASK. ASK rows go to
    `*_overrides_ASK.csv`; corrected and sent back in field 06, they win over
    the automatic reading.
  * Every S-99 fault rule that applies to each gear gets a status: ARMED,
    ARMED WITH STAND-IN, NEEDS DECISION, NEEDS LAYOUT, MISSING BITS ...
  * Outputs: `*_S99_bindings.xlsx` (Summary, Bindings, Coverage, Issues,
    Gears, Tracks, Signals, Routes, with engineer-check dropdowns) and
    `*_binding_pack.json` (format `rax-s99-binding-pack` v1, with the source
    files' SHA-256), which is what a fault board loads.
* The new code is in its own package (`bindings/`) and API module
  (`server/bindings_api.py`). Its files are kept under
  `<data_dir>/bindings/`, apart from the jobs, and removed after keep_days.
  Dispensation jobs, the desktop app and the command-line client are
  unchanged.
* Tests use a made-up station drawn by the test itself; no real station's
  contact sheet or drawing is in the repository.

## 3.3.0 – TOC as a PDF drawing

* **New: read the selection table from a vector PDF** (`io/pdf_toc.py`).
  This started from a submitted converter script, reworked after review:
  * Columns and rows come from the drawn grid, not from fixed page
    coordinates. Columns are the lines that cross many row lines, which
    ignores the page border, the title block and the short lines of grouped
    headings. Rows are the lines that cross the SR NO column, so a route
    drawn over several sub-rows stays one row.
  * Each column's meaning comes from its header text. The first NORMAL /
    REVERSE / TRACK CIRCUITS columns are the route's, the next ones the
    overlap's. A TOC with fewer columns, or columns in another order, is
    read correctly. The standard 22-column order is only assumed when no
    header can be read, and that is reported.
  * Text in any direction (upright, 90°, 270°) is read in order. Characters
    drawn twice for bold are kept once. Whole words go to one cell, so text
    running over a grid line is not cut in two.
  * Cover and notes pages are skipped. Pages without a repeated header use
    the columns of the page before. A row broken over a page end is joined
    back. Everything assumed, joined or skipped is listed.
  * Outputs: an Excel file with TOC, SELECTION TABLE and CHECK sheets.
* **Where it is used:**
  * Field 01 accepts the PDF; the desktop app offers to convert it to Excel
    first.
  * File → Convert TOC PDF to Excel… (Ctrl+P), with a page range.
  * `rax-toc-pdf` on the command line.
  * Server and web runs: a PDF TOC adds the PDF-TOC output and the TOC PDF
    notes in TOC-CHECK.
  * The old pdfplumber table reading stays as a fallback for PDFs with no
    drawn grid.
* `pdfminer.six` is now a core dependency (pure Python).
* A run creates its output folder if it is missing.


## 3.2.2 – desktop app: no squeezed rows, Alt menu with settings

* **Fixed: squeezed rows.** On a short window (or a wide, low screen) the
  rows were squeezed until the text and the YES / NO boxes were cut in half.
  Now every row keeps the height of its text and the form scrolls. The
  window opens tall enough for the whole form when the screen allows.
* **Menu bar on Alt.** Press and release Alt to show or hide the menu bar,
  as in Windows programs:
  * **File:** open TOC / output folder / chainage / VV file; load and save
    settings; open the settings folder; reset; exit.
  * **Run:** Generate TOC, Run function, Stop; open the 3.47, 5.16, square
    sheet and new TOC outputs.
  * **Settings:**
    * **Text size** (small, normal, large, extra large);
    * **Always show this menu bar**;
    * **Remember fields when closing**: the next start fills them in again;
    * **Server**: address, log in, log out, who am I.
  * **Help:** keyboard shortcuts, about.
* **Shortcuts** that work with the menu hidden:
  * Ctrl+O open TOC
  * Ctrl+L load settings
  * Ctrl+S save settings
  * Ctrl+G Gen TOC
  * F5 Run Fn
  * F1 shortcuts
  * Ctrl+Q exit

  Preferences are kept per user.


## 3.2.1 – .deb packages, install fix

* **Fixed:** a client install as a normal user failed with `Cannot update
  time stamp of directory 'rax_logic.egg-info'`. An earlier `sudo` server
  install from the same folder had left root-owned build files there. The
  installer now builds from a clean temporary copy of the source, and so
  does `bundle`.
* **`deploy/build-deb.sh`** builds Debian / Ubuntu packages:
  * `rax-logic-client`: desktop app (menu entry, `rax-logic`) and
    `rax-client`, in `/opt/rax-logic-client`.
  * `rax-logic-server`: systemd service `rax-logic` on port 8765 (or the next
    free one). It creates the first administrator login and shows it.
    `sudo rax-logic-user add|list|reset|disable|enable|remove` manages
    accounts.
  * Each package carries a ready Python environment, so installing needs no
    internet. Build on the same release as the target PCs. Install with
    `sudo apt install ./file.deb`.
  * Also in `setup.sh` (menu **d**).
* `pyproject.toml`: the license is now an SPDX string, which removes the
  setuptools deprecation warning; setuptools 77 or newer is needed to build.


## 3.2.0 – login ID and password per user, made by the server

* **Login accounts.** The administrator creates an account on the server
  with `sudo bash deploy/install.sh user add --name "SSE/Sig ADI"` (or
  `rax-server user add`). The server makes up the login ID (`rx` + 5 digits,
  or `--uid` to choose one) and a random 12-character password
  (`k7Pq-9mXt-3vRw`, no look-alike characters), and shows them once.
  * Only a PBKDF2-SHA256 hash of the password is kept, in `users.json` in
    the server's data folder.
  * The account commands are `list`, `reset` (new password), `disable`,
    `enable` and `remove`. Each takes effect at once; the server re-reads
    the file.
  * Five wrong passwords in a row lock a login ID for a minute.
* **Sessions.** A client logs in with its ID and password and gets a session
  key that is valid for `RAX_SESSION_DAYS` (default 30). The key is kept in
  `~/.rax-logic/client.conf`, never the password. Reset, disable or remove
  ends that user's sessions.
* **Own jobs.** Each job records who submitted it. Users see, download,
  cancel and delete only their own jobs; administrators (`--admin`) see all.
* **Where you log in:**
  * desktop app: a login dialog when "Run on server" needs it, plus a
    **Login** button;
  * web page: login ID and password at the top right, and Log out;
  * command line: `rax-client login --uid ID` (asks for the password),
    `whoami`, `logout`.
* **Installer:**
  * `install.sh server` creates the first (administrator) account and shows
    it. `--no-login` replaces `--no-token`.
  * `install.sh client --uid ID` logs in during the install.
  * `install.sh user …` manages accounts.
  * `setup.sh` asks for accounts when installing a server, and has a "manage
    login accounts" menu. For a client it asks for your login ID.
* **API:** `POST /api/login` (uid, password), `POST /api/logout` and
  `GET /api/me` are new. Other calls need `Authorization: Bearer <session>`
  once accounts exist.
* **Old token:** `RAX_TOKEN` still works as a server key (all jobs) for
  scripts, so servers set up with a token keep working after the update.


## 3.1.0 – shared berthing: overshoot runs back over opposite movements

* **New principle.** The next stop signal (S30, UP) and the opposite signal
  at the other end of the same berthing line (S31, DN) share the berthing
  01AT, 01BT. The DN movements into S31 (S21 → S31) came in over the track an
  UP overshoot past S30 runs out on. So the overshoot also follows them
  backwards, which covers an S30 → S21 movement the TOC does not have. It
  then continues backwards over the movements into the signal it passes
  (S3 → S21). It runs in the overshooting train's direction, so facing and
  trailing points are judged that way.
  * GRF: CO38_01D against S3_DMABM1 / S3_DMABM2 is now found. The path is
    01BT-124T-123T-118T-113T-DMBT, with the criss-cross point at PT113,
    572 m from S30. Isolation is 123/124N. This pair is only found when
    option 14 is above 572 m or blank.
  * GRF with no distance limit: 29 more pairs reach each other. 54 pairs
    that were rear-end only now also have a crossing path. At 120 m GRF is
    unchanged, because no backward meeting is that close. ADI (no chainage
    file) at 120 m: 6,531 pairs isolated, up from 6,170.
  * A backward path is used only where the layout links each track circuit
    to the next. A route listed out of running order (e.g. SH28_JKCL2D) gives
    none.
* **Berthing order.** 01AT, 01BT are listed in the same order in both
  directions, which made the point track circuit next to a berthing line
  look like it had one neighbour too many (a tie, so "check layout"). The
  berthing line now counts as one neighbour there. GRF: the 107 "check
  layout" pairs are now decided, all isolated. No other result changes.
* Isolation runs faster (ADI with no distance limit: 60 s, was 240 s).
  S, SH and CO movements with the same track are followed once.


## 3.0.0 – rear-end option, final polish

* **Option 15 – Isolation: consider rear-end movements? (default NO).**
  An overshoot can meet the other movement's route and then run on along it
  in the same direction. For example, CO38 → S30 overshoots onto the line
  S12 → S2 has just left, at PT103, 1,711 m beyond S30. There is no
  criss-cross point there; only a rear-end collision is possible.
  * With NO, such pairs are not isolated. They are listed in the ISO file
    PAIRS sheet as `rear-end ignored` (with the overshoot path) and counted
    on the SUMMARY sheet. They keep their 3.47 / 5.16 dispensation.
  * With YES, isolation is searched for them like any other pair.
  * A path is called rear-end only after the distance and facing-point
    checks, so pairs no overshoot can reach are still "separated".
  * GRF (no distance limit): 1,169 of 2,079 meeting pairs are rear-end only,
    CO38_01D / S12_12 among them.
  * The option is in the desktop app, the web page, settings files
    (`ISO_REAR_END=YES|NO`), the REST API (`iso_rear_end`) and `rax-client`
    (`--iso-rear-end YES|NO`).
* Fixed: a blank isolation distance ("no limit") sent from the web page or
  `rax-client` arrived at the server as the 120 m default. It is now sent as
  `none`.
* Web page: "Chainages to add" is renumbered 16; it clashed with option 13.
* Clean-up: unused imports and variables removed (pyflakes clean).
* README: isolation section updated for ISO-PT-N / ISO-PT-R and option 15.


## 2.3.0 – update command, interactive setup

* **All isolation points in ISO-PT-N / ISO-PT-R.** These columns hold the
  TOC's ISO points, the ones added by the isolation search, and the
  conditional ones with their condition:
  `111/112, 121, #109/110# with S38_3+S46_3`. A conditional point is locked
  only while one of the listed movements is set. Every function that reads
  these columns uses only the unconditional points: the locking (pairwise
  square sheet), criss-cross, the isolation search and the dispensation
  texts. The COND-ISO column is replaced by this; ISO-ADDED still says
  which points were added and for which pair. Helpers: `iso_split`,
  `iso_uncond`, `iso_join` in processing/point_format.py.
* Track circuits named after a calling-on signal that never appears in the
  TO column (e.g. UJN CO5T, CO11T, proved for calling-on clearance) are left
  out of the track layout used for isolation. They still count in the
  locking.

* Dispensation texts write isolation points like route and overlap points:
  `with isolation point/s (211/212N, 287/288N) & (275/276R)`, then
  `& track/s (…)`. This includes the points added by the isolation search.
  Before it was `with following isolation point/s (275/276R, 287/288)`,
  copied from the ISO column, with the N dropped.

* `bash setup.sh`: one-go interactive install / update / remove of server
  and client. It asks y/n and s/c questions, installs missing
  prerequisites, checks the port is free, confirms a summary, then runs
  deploy/install.sh.
* Fixed: adding the update command had dropped the installer's
  port-checking functions, so a busy port (e.g. another dashboard on 8080)
  was no longer refused. Restored.

* `sudo bash deploy/install.sh update` (server) / `bash deploy/install.sh
  update` (client) pulls the latest code, reinstalls and restarts the
  service. Settings, token, port and jobs are kept. Use `--no-pull` for files
  copied by hand. A client keeps its kind: command-line only, or desktop app.
* The installer always replaces the Rax Logic code itself, so an update
  takes effect even when the version number has not changed.
* Includes the berthing, post-to-post, isolation and overshoot changes
  below.


## 2.2.0 – isolation preferred over dispensation

* **New option 13 "Isolation (ISO) preferred over dispensation?"** (default
  YES) in the desktop app, the web page and `rax-client --iso YES|NO`.
* **Single overshoot only** (`processing/isolation.py`): one train is
  assumed to overshoot at a time; double overshoot is ignored, as for
  criss-cross movements.
  * A movement with an overlap stays within it (the overlap is its
    overshoot allowance, and its points are locked).
  * A movement without an overlap (calling-on, shunt) overshoots its next
    stop signal along the movements that can start from that signal's post
    (CO21 → S31: all routes of S31 / SH31 / CO31 / A31), then from the post
    at the end of each of those, and so on to the last stop signal. Those
    routes are not set, so their points are free.
  * The only limit is distance. A meeting counts if the criss-cross point
    (the point where the overshoot path enters the other route) is within
    option **14 "Isolation: min. criss-cross distance from next stop
    signal (m)"** of the next stop signal (default 120; blank = no limit).
    The distance is measured with the chainage file (field 03). Without
    chainage, only the movements from the next post are followed and every
    meeting on them counts.
  * An isolation point must be facing on the overshoot path, outside both
    movements' routes and overlaps. Its other leg must not lead onto the
    same route within 6 track circuits.
  * Isolation is needed where that overshoot reaches the other
    movement's **route**. Reaching only the other's overlap would need both
    trains to overshoot, and is ignored.
  * GRF example: CO21_01D overshooting S31 along S31_WCSL1 / S31_39 runs
    01BT-139T-(139/140 R)-140T-141T-146T into S33→S45's route at point 146,
    401.89 m from S31. Within the set distance, 139/140N goes into the ISO
    of S33_39. S17_04M / CO21_01D needs no isolation (double overshoot).
* **BERTH column** in the output TOC: each movement's berthing. A point
  track circuit is never berthing; CO-named track circuits (CO46T, proved
  for calling-on clearance) are not berthing; a list that ends on points
  (out of order, e.g. GRF S22_JKCL1D) takes the berthing of the other
  movements into the same post on the same line. Shunts into sidings have
  none, as no conflicting movement can follow.
* **Post-to-post rule in the locking too.** S, SH, A and CO from one post to
  the next post on the same line use the same track circuits and points.
  The TOC gives no track circuits for CO and no berthing for SH, by
  convention, so:
  * CO takes the track circuits of the S movement between the same posts on
    the same line. This was matched by signal number before (CO21 → S21); it
    is now matched by post;
  * an SH / A movement whose list does not end on its berthing gets it. The
    berthing is the last track circuits of RT-TC that carry no point number,
    usually a pair such as 01AT, 01BT or 05T, 05AT. It comes from:
    1. the S movement between the same posts; else
    2. a movement ending at the same next post on the same line; else
    3. any movement on the same line; else
    4. the line's track circuits by name (01T / 01AT / 01BT, never one with
       a point number).

  Effect: GRF unchanged (6,009 conflicting pairs); ADI 45,772 → 45,841
  (+69). The ADI additions are shunt movements now locked through their
  berthing, e.g. SH104_18D with 18T. Nothing was unlocked.

  An earlier draft of this rule matched berthing by name alone and took
  GRF 3AT/3BT (the approach of signal S3) as line 3's berthing; that is
  fixed.
* **Basic principles applied** (isolation):
  * a point track circuit carries the point number, at least 3 digits
    (121T; crossover 101/102 → 101T and 102T, or 101/102T); line track
    circuits (01AT, 3BT) have none;
  * facing / trailing is decided by point number and direction: DN (odd
    signal) → odd point ends facing; UP (even) → even ends facing. Diversion,
    and so isolation, is only possible at a facing point. This agrees with the
    TOC track-circuit order at all 2,994 checks for ADI and 548 of 564 for
    GRF; the 16 GRF exceptions are the S17/S19 lists at 112T already flagged
    as out of order;
  * S / SH / A / CO from one post to the next on the same line follow the
    same path and points to the same berthing. The shunt routes that leave
    out the berthing track circuits (GRF 32, ADI 85), or list them out of
    order (GRF SH17), take the matching S / CO list for isolation (locking
    unchanged).
* A pair already protected by an ISO point added for another pair is
  reported as isolated ("already in ISO of …") and its dispensation is
  dropped. It was shown as separated before.
* Layout check: links outvoted by the other routes (e.g. S38_01D listing
  01AT before 01BT in the UP direction) are set aside and listed. Only real
  ties hold pairs back as "check layout".
* The isolation point is a facing point outside both routes and overlaps,
  locked the other way. Where several cut every path, the one that locks
  the fewest other movements is chosen, Normal first:
  * nobody needs the other position: it is **added to ISO** (ISO-ADDED says
    for which pair);
  * otherwise it is **conditional**: COND-ISO `#139/140N# with S33_39 set`.

  Isolated pairs are left out of the 3.47 / 5.16 dispensation. Pairs that
  cannot be isolated (no free facing point on the overshoot path) keep it.
  Workbook `STN_<stn>ISO-gen…xlsx`: SUMMARY, PAIRS (with the overshoot
  path), BY MOVEMENT, LAYOUT CHECK, and the square sheet with isolated
  pairs marked I.
* The track layout is read from the TOC: RT-TC then OV-TC in running order,
  and the edge at a point used both Normal and Reverse is the toe.
  Doubtful orders are listed in LAYOUT CHECK, and pairs relying on them
  keep their dispensation (ADI: `581T/ALT`; GRF: e.g. the SH17 routes list
  109T last, S18/S20 swap 109T and 112T, S38 lists 01AT before 01BT).
* The ISO column in output TOCs keeps the R of a Reverse isolation point
  (`147/148, 438R`); a point without a letter is Normal. Before, N and R
  were both dropped, so a Reverse ISO point read as Normal there and in the
  3.47 / 5.16 texts.
* Corrected VV square sheet (option 08) could not read a square sheet saved
  by the tool: the route-name column was taken as data, so every cell was
  compared with the wrong partner. Fixed; a saved sheet fed back in now
  gives the same result.

## 2.1.0 – Linux server, client install, chainage prompt

* **Server** (`rax-server`, `server/`): web page plus REST API. Jobs run one
  per process, queued up to `RAX_WORKERS`; uploads and outputs are kept per
  job. Optional login token. Installed as a systemd service by
  `deploy/install.sh server`.
* **Client:** `deploy/install.sh client` installs the desktop app and
  `rax-client` (standard library only). The desktop app has a "Run on
  server" field; blank means run on this PC.
* **Desktop app runs jobs in a separate process** (`service/jobs.py`) and
  polls its progress. Before, the run was a thread inside the GUI that read
  widgets from that thread and could be started twice. A 5-minute GRF
  criss-cross run now never blocks the window for more than 0.1 s. Added a
  Stop button; Run and Gen TOC are disabled while a run is going.
* **Missing chainage is asked for and reported.** Before, the app never asked:
  a missing entry, or no chainage file at all, kept those pairs locked, and
  only the log said so.
  * The desktop app now lists the missing signals and points before the run
    and lets you enter them; the web page and `rax-client` have the same
    option.
  * Entered values are written to CH-USED; anything still missing goes to
    TOC-CHECK and a CH-MISSING template.
* **Criss-cross text is now the same on every run.** When an overlap point
  could be "busted", the point named in the text was taken from an unordered
  set, so it changed between runs (e.g. 133/134 vs 145/146 on GRF). The
  distances and locking were never affected. The lists are now sorted.
* Excel files now open without `python-calamine` (falls back to openpyxl);
  before, a plain install could not read `.xlsx` TOCs.
* `pyproject.toml` moved to the repository root and fixed (the old build
  backend name was invalid). Extras: `gui`, `server`, `fast`, `pdf`, `dev`.


## 2.0.1 – locking and dispensation fixes

Tested on GRF (`GRF_TOC_Final_01.04.2026.xlsx` + `GRF_CH-Signal_Point.xlsx`,
criss-cross 0–3000 m) and ADI. Regression tests: `make test`.

Check: the locking rules (point needed N by one route and R by the other,
shared track circuit, same line) were re-derived independently from the raw
TOC and compared pair by pair with the square sheet.

| Station | Conflicting pairs (rules) | Missed before | Missed now | Printed as permitted before | now |
|---|---|---|---|---|---|
| GRF | 6 009 | 214 | 0 | 98 | 0 |
| ADI | 45 772 | 1 620 | 0 | 2 351 | 0 |

### Conflict detection (`processing/locking.py`, `point_format.py`, `constants.py`)

| Bug | Effect | Fix |
|---|---|---|
| Route number stripped of `D`/`M` before the same-line lookup (`01D` → `01`) but the index kept `01D` | Two routes onto the same line (e.g. `CO21_01D` / `CO38_01D`) were not locked against each other | Both sides use `un_key()`: drops a trailing `D`/`M` after a digit and leading zeros (`01D` = `01M` = `1`, `5M` = `05M`) |
| Isolation points re-parsed with commas removed, so `824N, 821N` became one point `824821` | A route's own isolation points never matched; conflicts were found from one side only (`~`) | Isolation points read from `ISO-PT-N` / `ISO-PT-R` |
| `ISO-PT-N` kept only the last half of a crossover (`111/112N` → `112`) | Did not match `111/112R` in other routes | Full name kept |
| ISO track circuits blanked before the search | Isolation track circuits never caused a conflict | Kept from `toc_format()` |
| Track-circuit pattern `^\d+[A-Z]*T$` | `240/250T`, `259/260T`, `DMAT`, `JKCL1AT` … ignored | Pattern accepts `/` and letter names (`AXT` excluded) |
| `D`/`M` stripped from the ends of track-circuit lists | First/last name corrupted (`DMAT` → `AT`) | Only whitespace/punctuation stripped |
| Points limited to 3 digits | 2- or 4-digit points ignored | 1–4 digits |
| Run-together isolation entries `142T135T` | Read as one name | Split like `121N111/112N` already was |
| Calling-on routes have a blank (or `_`) RT-TC | CO routes never locked through track circuits | A CO<n> route with no RT-TC uses the RT-TC of the S<n> route to the same signal and line (TCK column shows them; RT-TC is left as entered) |
| Calling-on route lists overlap points but OV-TC is blank (GRF `CO3_JKCL1D`) | CO overlap never locked through track circuits | Such a CO route also takes the OV-TC of its S route (CO routes without overlap points do not) |
| No signal-post rule: routes from S5, CO5, SH5 and A5 (same post) were locked only if they happened to share a track circuit, point or line (earlier ADI sheet had 35 such pairs not fully locked, e.g. `S5_10M1` / `CO5_10D`) | Same-post routes could be dispensed together if the TOC omitted the first track circuit | Routes whose starting signals share a post number (`post_key()`: S/CO/SH/A + number) always conflict |
| Track circuits named with an underscore (UJN `1_2T`, `3_4T`, `01_01AT`, `10_10AT`) were not recognised | Routes sharing only such a track circuit were not locked | Pattern accepts `_` like `/`; any other unreadable entry (e.g. GRF `12T12`, ADI `471`, UJN `NLT2`) is listed in TOC-CHECK |
| A formatted TOC saved by an earlier run carries its old NEW-LOCK / NEW-LCK2 / NEW-DSP2 / TCK / END / texts | Old results could leak into the new run | Generated columns are cleared when the TOC is read |

### Square sheet and dispensation (`processing/square_sheet.py`, `criss_cross.py`)

* A conflict found from one side only is now **marked `~` on both cells and
  treated as a conflict everywhere** (lock list, dispensation, criss-cross).
  Before, `~` was dropped and the pair was printed as a permitted simultaneous
  movement.
* **Behaviour change for a corrected VV square sheet (option 08):** an `X`
  left on one side only now keeps the pair locked. To permit a pair, clear
  both cells.
* Criss-cross: a signal or point missing from the chainage file used to count
  as chainage 0, giving a false distance that could pass the min/max check.
  Missing chainage now means "no distance proof", so the pair stays
  conflicting, and the run logs which entries are missing.
* Criss-cross no longer rewrites the chainage file (it replaced blank or text
  chainages with 0 and dropped duplicates).

### Dispensation text (`processing/dispensation.py`)

* "up to S10 **with with** route point/s" and "up to S10 route point/s"
  (missing "with") fixed for main, sub and 5.16 texts.
* 5.16 texts now list isolation points (only shown before if the ISO cell
  literally said `YES`).
* Shunt lines no longer end with empty `()`; no double space after the line
  number.
* Permitted main movements are matched by exact route name, not by a regex
  substring.
* Criss-cross distance notes are separated from the movement text by a
  space (was `…121)[Dist.` / `vice versa.if OV point`), and the notes no
  longer contain double spaces (`to  FM`) or `S30(CH-…)`.
* Shunt lines print only the point groups a route has (no empty `& ()`).
* Direction rule (odd signal number = DN, even = UP) now uses the signal
  number, not the last character, so names like `S10A` are classified correctly.

### New

* **Criss-cross distance bands.** Field 12 "Distance bands (m)", e.g.
  `0-120, 120-300, 300+`. One set of 3.47 / 5.16 documents (and SQSH_CC,
  SQSH_XX, TOC, lists) is written per band, file names ending
  `_CC0-120m`, `_CC120-300m`, `_CC300m+`. A band `a-b` dispenses pairs whose
  criss-cross distance is > a and <= b; `300+` has no upper limit. Blank =
  old behaviour (min/max fields). Saved/loaded with the station settings.
* **TOC data check** (`STN_<stn>TOC-CHECK-gen-…xlsx`, every run): route points
  with no track circuit in RT-TC, overlap points with no OV-TC, CO routes with
  nothing to inherit, and permitted pairs where one route runs head-on to the
  other's start signal, and routes with the same signal, destination and
  overlap label but different overlap points (their printed headings read the
  same, e.g. ADI S5_06D / S5_06M both `OV1-113`). These are the TOC gaps that can make a conflicting
  movement look permitted.
* `processing/pipeline.py` (`run_dispensation`) holds the whole "Run Fn"
  sequence; the GUI calls it, so batch runs and the GUI give identical output.

* **App icon:** Indian Railways logo as window/taskbar icon and in the banner
  (`gui/assets/app_icon.png`, `.ico` for packaging).

### Not changed

* Home-signal auto-detect can pick wrong groups (on ADI it picked S87–S121).
  Check the groups before running.
