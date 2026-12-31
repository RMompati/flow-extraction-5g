# Crane flow-extraction spike

A Crane-native implementation of the Wireshark CSV flow extractor used for the
5G traffic datasets (`itsflows.py` / `final/tflows.py`). This is a port, not a
transliteration: the CSV reader, timestamp parser, port/flag/CID/RakNet
scanners, flow state, timeout heaps, feature accumulators, and CSV writers are
all Crane code in this directory. The Python reference dependencies (pandas,
numpy, psutil) are not installed here, so validation compares against the
existing `final/processed_data` outputs instead of re-running the Python
script.

Update (v0.54): the input path now streams with `std.fs.openLines`/`LineReader`
instead of loading the whole file, and the local `indexOfFrom`/hex helpers were
replaced by `String.indexOfFrom` and `std.string.toHex`/`fromHex`. See
[docs/V054.md](../../docs/V054.md).

## Validation summary

The port writes the same 534-column raw table and 541-column aggregated table
as the reference. Tests marked "0 cells" compare every cell by `flow_id` (and
`flow_id` order where noted) with exact equality after float parsing; the one
intentional exception is `end_time`, discussed below. Packet/byte totals and
protocol, termination-reason, and label distributions also match exactly. The
YouTube aggregate has one additional known exception in the reference's lossy
`quic_cid` numeric coercion, noted below.

| Input | Data rows / size | Flows | Result |
|---|---:|---:|---|
| `Zepeto_7.csv` | 8,349 / 1.18 MB | 344 | 0 differing cells; close order exact |
| `Teamfight_Tactics_6.csv` | 97,818 / 9.8 MB | 299 | 0 differing cells; one adjacent row swap |
| `Battleground_6.csv` | 308,848 / 32.1 MB | 2,586 | 0 differing cells; close order exact |
| `Roblox_1.csv` prefix (50k rows) | 50,000 / 4.9 MB | 3,597 (3,596 non-EOF compared) | 0 differing cells in raw and aggregated outputs |
| `YouTube_Live_2.csv` | 517,790 / 58.7 MB | 1,495 | raw 0 differing cells; aggregate only 364 `quic_cid` rounding differences |

The Zepeto, Teamfight, Battleground, and YouTube runs compare against
`final/processed_data/<file>.flows.csv` and `.flows_agg.csv`. The Roblox test
uses a 50,000-row prefix because the full file is 102 MB / 928k packets /
64,365 flows; all non-EOF flows in the prefix (3,593 RakNet close events and
3 idle timeouts) were compared against their reference rows. Every comparison
target is covered by a helper:

```sh
python3 compare_reference.py --ours-dir out \
    --reference-dir /path/to/final/processed_data --stem Zepeto_7

python3 compare_prefix_reference.py --ours-dir out_roblox \
    --reference-dir /path/to/final/processed_data --stem Roblox_1
```

Eleven in-language tests pass (`crane test`):

- CSV quoting/escaping/trailing fields and timestamp parsing.
- TCP ports/flags, QUIC CIDs, RakNet name ordering and unknown-message IDs.
- Compatibility window behavior, idle timeout/recreation, protocol-specific
  timeouts, and RakNet-close window/histogram behavior.

### Measured cost

The standalone binary was built with
`crane build -o /tmp/flow_extract_v054 src/main.crane` (153 KB). Timings/RSS
are for the compiled binary, excluding compiler startup:

| Input | Binary wall time | Max RSS |
|---|---:|---:|
| Zepeto_7 | 0.15 s | 3.7 MB |
| Teamfight_Tactics_6 | 0.26 s | 3.6 MB |
| Battleground_6 | 1.39 s | 11.6 MB |
| Roblox_1 prefix | 1.36 s | 16.5 MB |
| YouTube_Live_2 | 1.44 s | 8.5 MB |

`crane run` adds roughly 1.5 s of compile/link startup. Input is now streamed
through `std.fs.openLines`, so the current RSS is dominated by retained flow
state and the current chunk/row. Finished flows are still retained for EOF
closure and output order, so the 42 GB dataset (median file 174 MB; largest
6.07 GB) will still need incremental finished-flow output or another
memory-bounding design; whole-file input is no longer the blocker.

## Running

```sh
cd temp/flow_extract
crane test
crane build -o /tmp/flow_extract src/main.crane
/tmp/flow_extract <input.csv> <out_dir>
```

The CLI derives `app_label`, `activity`, and `category_label` from the path the
same way the reference does:

- `app_label`: first `_`-separated token of the parent directory name, lowercased
- `activity`: second token, or `general`
- `category_label`: grandparent directory name
- `source_file`: input basename

Overrides are available with `--app-label`, `--activity`, and `--category`.
The port writes `<stem>.flows.csv` and `<stem>.flows_agg.csv`.

## The reference run configuration is not the script default

The processed outputs were generated with protocol-specific timeouts and a
different global active timeout than the Python CLI defaults. The generated
run log (`final/processed_data/flow_extraction-1761744323.7813199.log`) records
the overrides:

```text
UDP:    idle 30, active 60
QUIC:   idle 30, active 60
GQUIC:  idle 30, active 60
RAKNET: idle 30, active 60
TCP:    idle 60, active 3600
```

The global values are not printed in the log. Matching `Teamfight_Tactics_6`
requires global `idle=60`, `active=300` (the Python defaults are `idle=60`,
`active=1800`). With the Python defaults the port produced 250 Teamfight flows
instead of 299: UDP flows merged across 60-second boundaries because the
protocol override was missing. With the reference-run configuration every
Teamfight flow, cell, and expected protocol family matches.

The port therefore defaults to the reference-run configuration. Global values
can be changed with `--idle-timeout`/`--active-timeout`; the five protocol
overrides are currently hardcoded and can be disabled with
`--no-proto-timeouts`. Supporting the reference's
`--protocol-timeouts-json` mechanism would be the next configuration step.

The reference log says 67 source CSVs were processed; the raw tree contains 75.
The processed reference only provides comparison targets for those 67 files.

Other feature settings were inferred from the output headers: time windows
`0.5,1,2,3,5,10`, histogram edges `0,64,128,256,512,1024,1500,9000`,
histogram windows `1,5`, sequence length 100, sequences enabled, histogram
counts disabled, and raw IAT accumulators dropped.

## Deliberate differences from the reference

### `end_time` nanosecond jitter

The reference sets `end_time` by converting the flow's float epoch back with
`pd.to_datetime(..., unit="s")`. That conversion produces values such as
`.903477` becoming `.903476954`, so `end_time` does not equal `last_seen` and
does not even use the input timestamp's precision. The port writes the exact
last-seen timestamp instead. This is the only cell difference in the validation
tables; on Zepeto it affects all 344 raw rows and 341 aggregated rows.

### Close order after key reuse

The reference heap entries store the flow key and, on pop, look up the
*current* active flow with that key. Idle entries are validated only by
generation. When an old flow with the same key had a generation matching a new
flow, an old idle entry can close the new flow within the same drain; this
changes close order (not values or termination reasons).

`Teamfight_Tactics_6` has one such case. Flows 21 (TLSV1.2) and 29 (TCP) both
close by idle timeout. Flow 21's real idle deadline is about 109 µs earlier,
but flow 29 has the same 5-tuple as earlier flows 27 and 28, and a stale gen=1
idle entry from flow 27 exists. The reference closes flow 29 before flow 21;
the port, which keys heap entries by per-flow index and validates generations
against that flow, closes flow 21 first. All other 297 flows are in the same
order.

The port avoids this stale-key bug by design. If byte-identical row order is
required for a comparison, sort both sides by `flow_id` or use
`--strict-order` only for datasets where the reference does not hit this case.

## Reference bugs and quirks reproduced

These are real behaviors in the reference implementation, not accidental port
choices. The port mirrors them so the extracted datasets remain comparable.

1. **Time-window break bug.** The per-window loop walks sorted windows and
   `break`s at the first window that the packet time exceeds. After the flow's
   first packet outside 0.5 s, every larger window stops being updated. The
   reference's `w0s` … `w10s` packet counts are all identical for all Zepeto
   flows. The port reproduces this and has a test marking the compatibility
   behavior. `w0s` is really the 0.5 s window because both `0.0` and `0.5`
   would serialize as `int(w)==0`; the reference's default window list starts
   at 0.5.
2. **RakNet close continues mutating a finished flow.** `close_flow` is called
   inside the RakNet update block. The finished list keeps a reference to the
   same dict, so the later window-count, histogram, and generation updates
   still mutate it. Per-window IAT statistics were already finalized, and the
   sequences were padded at close, so the closing packet:
   - counts in total packets/bytes and global IAT (updated earlier),
   - counts in window packets/bytes and histograms,
   - does **not** change the finalized per-window IAT statistics,
   - is not appended to sequences,
   - still increments `gen`.
   The port mirrors this and validates it with a direct test.
3. **RakNet known-name order.** The reference scans a dict in insertion order
   and stops at the first substring. Shorter names shadow longer ones:
   `connection request accepted` matches `connection request` first, and
   `unconnected ping open connections` matches `unconnected ping` first.
4. **RakNet guard casing.** `_parse_info_fast` only calls the RakNet parser
   when the original Info contains `#`, `Connection`, `Unconnected`,
   `Connected`, or `Unknown message ID` with that casing. The parser then
   lowercases the Info. Lowercase connection-event names can therefore be
   missed entirely.
5. **First-packet-only `raknet` flag.** `flow["raknet"]` is initialized from
   the first packet and never set later; later RakNet packets update
   `proto_family` but not the baked `raknet` column. RakNet close/established
   flags do update.
6. **Expected-protocol relabeling is effectively broken for multi-word apps.**
   `_extract_labels_from_path` splits the parent folder on `_` and keeps only
   the first token as `app_label`, while `get_expected_protos` compares against
   full keys such as `geforce_now`, `kt_gamebox`, `teamfight_tactics`,
   `youtube_live`, and `ms_teams`. Those never match. The table also has the
   typo `afreectv`, and YouTube Live shares the `youtube` label whose expected
   protocol is `QUIC`, so GQUIC YouTube Live flows are relabeled `other`. The
   log shows 748 such relabelings for `YouTube_Live_2.csv`. The port mirrors
   this behavior; its Zepeto (326/18) and Battleground_6 (1596/990) label
   counts match the reference exactly.
7. **Aggregate numeric coercion loses string columns.** The final
   `pd.to_numeric(errors="coerce")` pass applies to columns such as `key`,
   `quic_cid`, and `raknet_phase`. In the reference aggregate:
   - `key` is always `0.0`,
   - hex QUIC CIDs become `0.0` (e.g., `YouTube_1.flows_agg.csv`),
   - `raknet_phase` strings become `0.0`,
   - `start_time`, `end_time`, and `last_seen` become integer nanoseconds.
   The port mirrors this so the aggregated schema and values stay comparable.
   These columns are unusable for analysis in the reference aggregate and
   should probably be excluded from that coercion in both implementations.
   One further artifact: pandas's string-to-number rounding for long all-digit
   CIDs can differ from libc `strtod`. On `YouTube_Live_2`, raw `quic_cid`
   cells match exactly, while 364 aggregate `quic_cid` values differ by one
   ULP. The port uses `strtod`; matching pandas's last-bit behavior would
   require emulating its numeric parser.
8. **`end_time` jitter**, as described above.
9. **RakNet heap key reuse**, as described above.
10. **Feature-flag defaults in the script do not match the generated data.**
    The script defaults are `include_sequences=False`, `seq_max_len=30`, yet the
    processed outputs have 100 sequence positions and sequence columns. The
    port implements the settings actually present in the processed headers.
11. **Column names and ordering.** The port matches the reference's 534/541
    columns exactly, including the `seq_iats1` spelling (the help text says
    `seq_iat_1`) and the placement of `termination_reason` in the aggregate.

## Language findings

### Helped

- Classes, owning `List`/`Map`, and compile-time drop rules made the explicit
  flow state easy to reason about. `Map<String, Int>` plus `List<Flow>` gave a
  practical active-flow table without a mutable Map reference.
- Byte indexing, slicing, `toUpper`/`toLower`, `trim`, `split`, `sort`, and
  `Option`/`Result` were enough to remove the regex dependency entirely and
  write targeted Wireshark Info scanners.
- A native binary gives good throughput: 309k packets in 1.39 s with 11.6 MB
  RSS, and 518k rows in 1.44 s with 8.5 MB RSS after streaming input was added.
- Structured compile errors and the in-language test runner made the port
  testable without adding another language runtime.

### Gaps closed in v0.53–v0.54

The spike surfaced these language-level issues, which are now committed in
v0.53 and v0.54 (see [docs/V053.md](../../docs/V053.md) and
[docs/V054.md](../../docs/V054.md)):

1. **LLVM-invalid float literals.** Literals such as `0.000001` were emitted as
   `1e-06`, which LLVM rejects for a `double`/`float` context. Scientific
   literals now always have a decimal mantissa; non-finite literals use
   type-aware hexadecimal constants.
2. **Full-precision float output.** Default float interpolation is `%g` with
   six significant digits, which is unusable for CSV export. A `g` format
   conversion was added (`{x:.17g}`), leaving the default printing behavior
   unchanged.
3. **Missing String methods.** `String.contains` and `String.endsWith` now
   mirror the existing `startsWith`, with the same shared-`ref String`
   argument rule.
4. **No streaming file input.** `File.read(maxBytes)` returns chunks, and
   `std.fs.openLines(path)` returns a buffered `LineReader` with
   `readLine() -> Result<Option<String>, Int>`. The port now uses this for its
   input (replacing `readFile`/whole-file line splitting); CRLF, a missing
   final newline, empty lines, and EOF are handled by the reader.
5. **No start-offset substring search.** `String.indexOfFrom(ref substring,
   start)` now exists, with a `str_index_of_from` runtime helper. The local
   `text_util.indexOfFrom` helper was removed from the port.
6. **No hex parse/format helpers.** `std.string.toHex(value, minDigits = 0)`
   and `std.string.fromHex(text)` now handle lowercase/uppercase, optional
   signs and `0x`, overflow, and the full signed 64-bit range. The port uses
   them for RakNet IDs and unknown-ID formatting.

### Still open or worked around

- **Finished flows are still retained.** Input is now streamed (v0.54), but the
  extractor keeps every flow until EOF so it can emit close-ordered output.
  The 42 GB corpus will still need incremental finished-flow output or another
  memory-bounding design; whole-file input is no longer the blocker.
- **No CSV standard library.** A line-oriented RFC-4180-ish parser is included
  here. It does not handle quoted fields containing newlines, and it has no
  encoding fallback (the reference tries UTF-8/latin-1/windows-1252/etc.).
  Record-oriented streaming CSV would be a useful standard addition.
- **No `List<struct>`.** The reference's `(deadline, gen, key)` heap entries are
  represented with parallel primitive lists. A `List<Entry>` heap would be the
  natural code; a small priority-queue type or struct lists would remove the
  workaround.
- **No streaming String builder / consuming `std.string.join`.** Rows are
  assembled as `List<String>` and concatenated with `+`. It is fast enough for
  the validated files, but a `StringBuilder` or write-side join would be better
  for tens of thousands of flows.
- **No regex, date/time parser, or timestamp formatter.** The port contains
  local CSV, timestamp-to-nanoseconds, and Info scanners; these are candidate
  standard-library pieces.
- **Parser conveniences encountered:** trailing commas in call/constructor
  argument lists are rejected; match arms cannot contain blocks or `return`;
  `?` requires the Option/Result payload type to match the enclosing return
  type; `String.toInt`/`toFloat` are free functions rather than methods;
  constructors cannot have bodies or class-field initializers, making `Flow`
  construction verbose; `open` is a reserved keyword. None blocked the port,
  but each cost a small rewrite.
- **No priority queue, no `Set` iteration (used only in probes), and
  `len(Set)` is rejected while `Set.len()` works.**

## Files

- `src/csv_reader.crane` — CSV line parser and CSV escaping/row join.
- `src/time_util.crane` — civil-date/epoch/nanosecond timestamp parsing.
- `src/text_util.crane` — byte scans, ASCII folding, and list/string joining.
- `src/format_util.crane` — 17-significant-digit float text, booleans, numeric
  coercion matching the reference aggregate.
- `src/raknet.crane` — RakNet name/ID tables and parsers.
- `src/packet.crane` — Wireshark Info scanners for ports, flags, CIDs, STUN,
  RakNet.
- `src/flow.crane` — flow state, IAT/window/histogram/sequence accumulation,
  timeout heaps, active-flow extraction.
- `src/output.crane` — 534-column raw and 541-column aggregated writers.
- `src/main.crane` — CLI, streamed CSV row loop, labels, per-protocol
  timeouts.
- `tests/test_parse.crane`, `tests/test_extract.crane` — in-language tests.
- `compare_reference.py`, `compare_prefix_reference.py` — validation helpers.
- `data/Metaverse/Roblox/Roblox_1.csv` — 50,000-row labeled prefix used for the
  RakNet comparison; `out/`, `out_roblox/`, and `out_youtube/` hold generated
  outputs.

## Recommended next steps

1. Decide whether the reference bugs (window break, aggregate coercion, label
   mapping, post-close RakNet updates) should be fixed in the Python pipeline
   first. The port currently mirrors them for parity; a `--fixed` mode could
   then implement the intended semantics on both sides.
2. Add incremental finished-flow output / memory-bounded flow storage before
   trying the full 42 GB corpus. Input is now streamed, but finished flows are
   retained; the 102 MB Roblox file would still produce roughly 18× the 50k
   prefix (about 500 MB of CSV and tens of thousands of retained flows).
3. Expose the remaining feature/timeout configuration (JSON protocol timeouts,
   windows, histogram bins, sequence length, raw/agg toggles, packet map,
   manifest/combined output).
4. Validate the rest of the 67 processed files, especially the >1 GB files,
   now that input streams. The current evidence covers TCP, UDP, TLS, DNS,
   HTTP, QUIC/GQUIC, RAKNET, and non-TCP/UDP protocols through the five targets
   above.
