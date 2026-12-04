# Shared Chinese and English dictionary library

The dictionary now opens at search and shows senses and usage before teaching
diagrams. The original learning demonstrations remain in a separate tab.
Dictionary data is shared; child learning records, review permissions and age-stage
boundaries are unchanged. This is not an officially licensed Xinhua Dictionary.

## Data and installation

`DictionaryLibrary` provides the same source definitions to the web and device
lookup paths. It does not fetch Internet data during ASR candidate recognition.

* Open English Wordnet 2025 supplies English senses and examples for 126,599
  supported headwords from the application JAR, including a standalone A–Z
  directory. Attribution goes to the Open English Wordnet team and Princeton
  WordNet. Release details and conditions are in the [upstream downloads](https://en-word.net/downloads).
* ECDICT provides the extended bilingual directory, Chinese definitions and
  inflections. ECDICT base CSV, source Git blob
  `0e527e22e0e0d22f012b0ed251a8dddd5891773b`. The current install has **755,867**
  normalized searchable entries. The 66,009,548-byte CSV is converted into 128
  compressed text shards and letter indexes; installed files occupy about 36 MB.
  This is not the separately released 3.4-million-entry enhanced dictionary.
  The upstream MIT license and README are retained beside the pack.
* Chinese: source-attributed Chinese Wiktionary data from Kaikki is fetched per
  word. This uses the **Chinese edition**, not English glosses for Chinese words.
  Text retains its original spelling, examples and CC BY-SA/GFDL attribution.
* Existing CC-CEDICT word-level simplified/traditional mappings connect entries
  such as 学习 and 學習. Ambiguous forms such as 發/髮 remain separate senses with
  their source headwords. Mapping resources preserve CC BY-SA 4.0 notices.
* Existing Make Me a Hanzi stroke paths, pinyin recordings, CMU pronunciations,
  prepared phonics and illustrations remain separate teaching resources.

A clean API installation can browse and look up the bundled English dictionary
and play its 253 offline recordings immediately. To add the larger bilingual
ECDICT directory, run this optional installer from the repository root.

```powershell
.\.runtime\venv\Scripts\python.exe scripts\prepare_dictionary_library.py --english --output main\manager-api\data\dictionaries
```

The installer checks source size and Git blob identity, creates a verified pack in
a sibling temporary directory, then publishes it. It reuses an identical verified
installation. It does not download models, bulk audio or full Wiktionary dumps.

Derive the small variant index from an already-downloaded CC-CEDICT source:

```powershell
.\.runtime\venv\Scripts\python.exe scripts\build_dictionary_variants.py --source .runtime\education-resource-cache\cedict --output main\manager-api\src\main\resources\education
```

The normal education resource builder also creates this index. Do not rerun that
entire builder merely to refresh variants: it also regenerates teaching resources.

## Runtime bounds and API

The default external data directory is `data/dictionaries`, relative to the API's
working directory. Override with `education.dictionary.directory` or
`EDUCATION_DICTIONARY_DIRECTORY`. Deploy the external `ecdict` subdirectory when
shipping the bilingual expansion. A normal Maven build includes the Open English
Wordnet shards, their A–Z indexes, and the Commons recordings in the API JAR.

* `GET /education/dictionary?query=...&reading=0`: existing route and media fields
  remain compatible; adds `dictionaryDefinitions`, `dictionarySources`, source
  headwords, inflections, dictionary status and stale-data notice.
* `GET /education/dictionary/info`: installed entry count, source version,
  installed size and cache limits. No filesystem paths or credentials are exposed.
* `GET /education/dictionary/search?query=ming&language=zh&page=1`: pinyin or
  `部首:氵` character candidates from the existing local character index.
* Web whole-word playback uses bundled credited regional recordings first.
  For an eligible unrecorded English word, `preferRecording=true` on the existing
  word-pronunciation route requests a licensed Commons Ogg, with a nine-second
  lookup budget and a local demonstration fallback. See [recording coverage and
  attribution](DICTIONARY_BOOKS.md#英文发音与来源).
* English search supports prefixes, for example `query=ap&language=en&page=1`.
  The web accepts `ap*` and uses the same paginated search endpoint.

Input bounds remain explicit: 16 Chinese characters, or English lexical keys of
at most 64 characters / 32 letters. Prefix lookup and phonetic/radical lookup use
indexes; they do not require full-source browser downloads.

Online source responses are HTTPS, fixed-origin, bounded to 1 MB, and share an
approximately 3.2-second device acquisition budget across source variants. Web
lookups allow up to 10 seconds for a first download, and share the same cache.
At most four different online lookups run at once. Concurrent identical requests
share one fetch, without a background executor queue. ASR candidate checks use
only installed or already-cached definitions.

Per-word cache: 64 MB / 2,048 files maximum; LRU memory is bounded to 96 entries.
Normal cached text is fresh for 30 days; incomplete source updates retry earlier.
When refresh fails, cached definitions remain readable with an explicit notice.
Not found, source unavailable and missing teaching media are separate states.
The cache evicts only its own hashed files and never removes installed packs.

With `education.dictionary.online=false`, the bundled Open English Wordnet
entries, 253 recordings, any installed ECDICT expansion, and previously cached
definitions continue to work. Uncached Chinese words
then have only the pre-existing local teaching/pronunciation resources.

## Display and compatibility

Senses are paginated, not discarded when switching UI tabs. English Chinese and
English glosses are independently selectable. The teaching tab retains Chinese
stroke animation, pinyin, word illustrations, English spelling and reviewed
phonics. Words without reviewed phonics or illustrations are not given fabricated
diagrams. Source text is never replaced by an AI-invented definition.

Device responses keep the existing card schema and bounded spoken summaries;
full dictionary text stays on the server/web. Original child-output filtering,
Taiwan GPT-SoVITS voice, media timeline and hardware control code remain in place.
Software verification does not replace physical screen/audio acceptance.

## Verification

Offline tests cover source matching, bounded failures, restart/offline cache,
concurrent deduplication, stale reads, source hashes, simplified variants and
shared device/web definitions. Live upstream tests run only when explicitly
enabled. Use `-Ddictionary.live=true` and `dictionary.live.path` for the extended
bilingual dictionary, or `-Ddictionary.audio.live=true` for a real Commons
recording beyond the bundled lessons.
Existing database flow tests require their isolated test schema. The helper
`scripts/prepare_education_fixture.py` updates only that exact test schema to the
existing age-stage structure; it never migrates production tables.

## Local release verification — 2026-11-03

The release passed 92 backend checks (including 44 isolated database learning
flows), 223 frontend checks, and eight browser acceptance groups. Live checks
covered Chinese senses, simplified/traditional source forms, rare characters,
English words outside the prepared teaching set, source attribution, indexed
search, pagination, retry, teaching diagrams and narrow screens. English word,
letter-spelling and prepared phonics audio plus the original Chinese pinyin
recording were verified as software responses without playing device audio.

Homophone matching uses local pronunciation data only; it cannot accidentally
start an online definition download. Source retrieval is performed after a
dictionary lookup has been selected. Voice configuration, card protocol source,
child bindings, plans and learning records were fingerprinted before/after the
release. This release changes API/web code and external text data, not firmware.
