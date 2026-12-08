# GPU price dashboard: setup

The dashboard is a static web page in `docs/`, published with GitHub Pages and
rebuilt automatically after every scraper run.

## Files

| File | What it does |
| --- | --- |
| `build_dashboard.py` | Reads every provider CSV, converts prices to USD per GPU-hour, writes `docs/data/series.json` |
| `docs/index.html` | The dashboard page (filters, chart, coverage table, notes) |
| `docs/data/series.json` | Data for the page; regenerated daily, don't edit by hand |
| `.github/workflows/dashboard.yml` | Runs `build_dashboard.py` after each scraper workflow finishes, then commits the new data |
| `google.py` (changed) | Now appends each day's Google prices instead of overwriting the file |

## One-time setup

1. Add these files to the repo and push to `main`.
2. On GitHub: **Settings → Pages → Build and deployment**. Set Source to *Deploy from a branch*, Branch to `main`, folder `/docs`. Save.
3. After a minute or two, the site is live at `https://bw0410.github.io/gpu-compute-scraper/`.
4. **Actions → Build price dashboard → Run workflow** to test the automatic rebuild once.

## Daily flow

Scrapers run (existing workflows) → `dashboard.yml` starts when each finishes → `series.json` is rebuilt and committed → GitHub Pages republishes the page.

## Preview locally

The page loads its data with `fetch`, so it must be served, not opened as a file:

```bash
python build_dashboard.py
cd docs && python -m http.server 8000
# open http://localhost:8000
```

## Adding a new provider

Write a `load_<provider>()` function in `build_dashboard.py` that returns the standard columns
(`date, company, gpu, product, gpu_count, region, price_type, os, price_per_gpu_hr`), and add it to `LOADERS`.
If a provider breaks, the build prints `FAILED` for it and still builds the page from the others.
