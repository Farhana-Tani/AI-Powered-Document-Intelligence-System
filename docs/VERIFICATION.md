# Verification record

## Reviewed copy

The Linux run used Python 3.12, SQLite, Tesseract and the offline hashing embedder. See [the test log](TEST_RESULTS.txt) for all 83 test names and a non-blocking Starlette TestClient deprecation warning. The React production build completed with Vite 5.4.21. See [build output](BUILD.txt) and [benchmark data](../backend/eval/results.json).

A browser test ran Chromium against Vite and FastAPI in rules mode with an empty database and the ten supplied examples. The [browser transcript](BROWSER.txt) records the outcomes. Each result is tied to these files and this data state.

| Check | Observed result |
|---|---|
| Upload the truncated PDF and reprocess once | Two read attempts, two failure events, no local upload path in the displayed failure or history |
| Correct EV-0246 to 8417.06 | Saved, searchable, subsequent reprocessing blocked with HTTP 409 |
| Meaning only, vendor Northwind Traders | Four hits for that supplier, including two source documents for EV-0041 |
| Keyword, Northwind | Four hits |
| Hybrid search, EV-0042 | Two sources |
| Compare batch PDF and spreadsheet | Five compared, four matching, one different |
| Compare duplicate PDFs | One compared, one matching, zero differences |

The local model adapter has three tests with simulated Ollama responses. They exercise the sample workflow, refusal of a remote model and offline fallback. The reviewed launcher, Windows batch file, Docker, hosted AI and PostgreSQL still need platform-specific checks. The browser test used rules mode. No live model run was made on the reviewed copy.

## Earlier Windows run

The original project passed 71 tests after Tesseract was available. The supplied [earlier benchmark](../backend/eval/windows_reference.json) recorded 98.2% header accuracy, 38.0 s for 145 inputs and 3.6 s on the 1,000-page digital PDF. Timings depend on the machine and background load.

The operator reported one live local hybrid sample with qwen2.5:1.5b on the earlier launcher. EV-0001 took 43.8 s with one model call, 8/8 model fields, 8/8 final fields and matching line items. This is a connectivity and single-example check. There was no full-dataset model benchmark.

## Repeating the optional browser test

Use an empty disposable instance with rules mode, Tesseract and no authentication. Set DATA_DIR to a new directory and ensure DATABASE_URL is unset before starting the backend. Start Vite on port 5173. The test uploads synthetic files, modifies a synthetic total and leaves the resulting records in that instance. It checks that the database has zero documents before adding anything.

From the project root in a separate terminal, run the following commands if Playwright is not installed. The browser dependency is optional and independent of the backend tests.

```sh
npm install --no-save --package-lock=false playwright
npx playwright install chromium
node browser_smoke.cjs
```
