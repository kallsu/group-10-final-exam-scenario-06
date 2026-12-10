# Shared dashboard foundation — PR 04

Python dashboard owned by Kai. Shared conventions were reviewed by Kass, as confirmed by the team lead. This stage displays temporary S06-X01–X04 and X20 readings from James's `typed_fixtures()` and `ProcessedReading` contract. It makes no claim of live SQL, MQTT, device effects or end-to-end acceptance.

## Start locally

Use Python 3.12 or newer from the repository root:

```sh
python -m pip install -r dashboard/requirements.txt
python -m uvicorn dashboard.app:app --host 127.0.0.1 --port 18081
```

Open http://127.0.0.1:18081/monitoring. The page always labels this stage as a temporary fixture preview. Fixture timestamps are historical observation times. No SQL credentials or broker connection are required.

## Shared conventions

- `app.py`: application factory and route registration, owned by Kai. `/` redirects to `/monitoring`.
- `monitoring.py`: original-reading presentation. `fixtures.py` supplies temporary typed records, to be replaced in PR 06. Live filtering, event lookup and retrieval-error integration belong to PR 06.
- `templates/base.html`: shared navigation and content block. `/control` is reserved for Kass's PR 11; the navigation label is non-interactive until implemented.
- `templates/components.html`: autoescaped notice, badge, metadata, reading-card and empty-state macros. Kass can import these into separate control templates.
- `static/styles.css`: shared colors, spacing, focus styles and responsive layout. Kai owns common changes; Kass owns later control modules.
- Preserve original values, units and fractional UTC observation times. Boolean false and numeric zero are valid readings. Missing source metadata reads “Not supplied.” Telemetry acceptance is separate from device state.
- At 390 px cards stack, long identifiers wrap, and links remain keyboard-accessible with 44 px targets. No external fonts, scripts or assets are required.

Compose, Docker, shared startup and backend integration remain with their owners. This application runs separately on loopback port 18081.

## Verification

```sh
python -m pip install -r dashboard/requirements-test.txt
python -m unittest discover -s tests -p test_dashboard.py -v
```

For browser checks, use Node 22 and Microsoft Edge, start the application and set `S06_DASHBOARD_TEST_URL` to `http://127.0.0.1:18081`. Then run:

```sh
npm install --prefix dashboard --no-save --package-lock=false playwright-core@1.61.1
node tests/test_dashboard_browser.cjs
```

Browser tests check desktop and 390 px overflow, card stacking, long identifiers, keyboard navigation and interaction target height. Store screenshots outside the repository. No evidence files are generated.

An existing Playwright installation may be used by setting `S06_PLAYWRIGHT_MODULE` to its absolute module directory. Browser tooling is test-only; the application remains Python with server-rendered HTML and CSS.
