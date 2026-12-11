# connectors — tender scrapers

Each connector turns one kind of source into a list of `RawNotice`s. Sources are listed in
`config/sources.yaml`; the `connector:` name picks the class (see `registry.py`).

## Try one in a single command

```
python -m connectors.quickrun --list
python -m connectors.quickrun ungm
python -m connectors.quickrun worldbank --set countries=[Bangladesh,Nepal] --csv wb.csv
python -m connectors.quickrun html https://example.org/tenders --set max_pages=5
```

`--set key=value` sets the same keys you would put under `config:` in `sources.yaml`.
`--json FILE` / `--csv FILE` save the results, `--detail` also runs `fetch_detail`.

## Connectors and their settings

| connector | source | main `config` keys (defaults) | pages |
|---|---|---|---|
| `worldbank` | World Bank procurement API | `countries` [Bangladesh], `rows` 100, `max_pages` 5, `consulting_only_countries` | `os` offset; stops when a page is all past deadline |
| `ted` | EU TED search API | `queries`, `lookback_days` 60, `limit` 100 (≤250), `max_pages` 10 | `page` |
| `contracts_finder` | UK Contracts Finder | `keyword_filter`, `lookback_days` 14, `limit` 100, `max_pages` 5 | `links.next` |
| `grants_gov` | US Grants.gov | `keywords` [Bangladesh], `rows` 50, `max_pages` 10 | `startRecordNum` |
| `ungm` | UN Global Marketplace | `countries` (names), `keywords`, `notice_types`, `max_pages` 20 | `PageIndex`, 15 per page (site max) |
| `egp` | Bangladesh e-GP | `natures` [consulting] (goods / works / consulting / physical_services / all), `methods` (e.g. [IC]), `page_size` 100, `max_pages` 10 | `pageNo` |
| `undp` | UNDP procurement notices | `countries` [BGD] (office codes) | – |
| `reliefweb` | ReliefWeb consultancy posts | `appname` (required), `countries`, `types` [Consultancy], `limit`, `max_pages` | `offset` |
| `rss` | any RSS/Atom feed | `feed_url` | – |
| `html` | any web page | `mode` (link_harvest / selectors), `max_pages` 3, `max_items` 60, `max_total` 300, `follow_links`, `login` | follows "Next" links |
| `playwright` | JavaScript sites | as `html`, plus `wait_for_selector`, `wait_until`, `next_selector`, `timeout_ms` | clicks `next_selector` or follows "Next" |

## Individual vs Firm, relevance, deadlines (applied to every connector)

`registry.get_connector_class()` wraps each connector so its results pass through `postprocess.py`:

- **Individual / Firm tag** (`bidder_type`: individual / firm / unknown). Taken from the source's own
  method where it has one (e-GP `IC`, World Bank "Individual Consultant Selection", UNDP
  "IC - Individual contractor", UNGM "Call for individual consultants"), otherwise from the title and
  description (`classify.py`). It says `unknown` rather than guess.
  **To store it, add `bidder_type: str = "unknown"` to `RawNotice` in `core/models.py`**, and let the
  dashboard group by it. `quickrun` already prints Individual and Firm separately (`--only individual`).
- **Relevance**: supply / construction / repair notices with no consulting angle are dropped.
  Per source: `relevance: {enabled: false}`, `include: [health]`, `exclude: [catering]`.
  World Bank contract awards are skipped (`skip_notice_types`).
- **Deadlines**: when a source gives none, one is read from the text (`deadlines.py`: English and
  Bangla, "closing date", "last date of submission", "apply by", 18-Dec-26, 15/01/2027 ...).
  Expired notices are dropped unless `keep_expired: true`.

New sources for individual consultancies: `egp` (Bangladesh e-GP, method IC), `undp`
(UNDP procurement notices), `reliefweb` (consultancy posts; needs a free approved `appname`).

## Which sites are broken?

```
python -m connectors.quickrun --check config/sources.yaml --csv health.csv
```

Runs every enabled source once and labels it OK / EMPTY / BLOCKED / NOT_FOUND / SERVER / TIMEOUT /
SSL / DNS / LOGIN / ERROR with what to do about it (see `health.py`).

## Sites that need a login (`html`, `playwright`)

```yaml
config:
  login:
    url: https://portal.example.org/login
    username_field: Email          # form field names (html)
    password_field: Password
    username_env: PORTAL_USER      # names of env vars, never the password itself
    password_env: PORTAL_PASS
    success_text: Sign out         # how we know it worked
    # code_field: Otp / code_env: PORTAL_OTP       one-time code, if the site asks for one
    # username_selector / password_selector / submit_selector    CSS, for playwright
    # verify: dummy                placeholder for testing: accepts any login, sends code 000000
```

`verify: dummy` is a stand-in only — it does not check anything. Switch to `success_text`
(the default `verify: text`) before trusting a source. Details in `auth.py`.

## Fixed on 2026-12-11

- **UNGM** works again (checked live: 55 open Bangladesh notices over 4 pages). It needed the token in a
  `RequestVerificationToken` header plus the session cookie, and a page size of 15 at most. Titles,
  agency, deadline, published date, type, reference and country now come from the result row.
- **World Bank** really filters by country now (`project_ctry_name_exact`; the old
  `countryshortname_exact` was silently ignored and returned notices from every country).
- Pagination for World Bank, TED, Grants.gov, UNGM, HTML and Playwright.
- Playwright sources now report a hint when empty and drop duplicates.
