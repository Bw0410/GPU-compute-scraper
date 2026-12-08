
import os
import re
import time
from datetime import datetime, timezone

import pandas as pd
from playwright.sync_api import sync_playwright

URL = (
    "https://cloud.google.com/products/compute/"
    "pricing/accelerator-optimized"
)

OUTPUT = "google_cloud_gpu_pricing.csv"

# Every pricing table on the page (Pricing Table 1, 2, 3, ...), not only the first,
# so A2 (A100), A3 (H100/H200), A4 (B200) and G2/G4 machines are all captured.
TABLE_SELECTOR = (
    '[role="region"][aria-label^="Pricing Table"] table'
)

MAX_RETRIES = 3
UPDATE_WAIT_MS = 1500


def find_gpu_tables(page):
    """
    Return the indexes of every visible machine pricing table,
    and print what was found so a layout change is easy to spot.
    """

    tables = page.locator(TABLE_SELECTOR)
    found = []

    for i in range(tables.count()):
        table = tables.nth(i)

        try:
            table.scroll_into_view_if_needed(timeout=3000)
        except Exception:
            pass

        headers = [
            h.strip()
            for h in table.locator("th").all_inner_texts()
        ]
        visible = table.is_visible()
        # machine tables (A2/A3/A4/G2/G4...) and the per-GPU price table for N1 GPUs
        usable = visible and any(
            "Machine type" in h or "GPU price" in h for h in headers
        )

        print(
            f"  Table {i}: visible={visible}, usable={usable}, "
            f"headers={headers[:6]}",
            flush=True
        )

        if usable:
            found.append(i)

    if not found:
        raise RuntimeError("No GPU pricing tables found")

    return found


def get_gpu_table(page, table_index):
    """The table_index-th pricing table on the page."""

    return page.locator(TABLE_SELECTOR).nth(table_index)


def get_table_title(page, table_index):
    """Nearest heading above the table, e.g. 'A3 machine types'."""

    return get_gpu_table(page, table_index).evaluate("""
        table => {
            let el = table;
            while (el) {
                let prev = el.previousElementSibling;
                while (prev) {
                    const h = prev.matches("h2,h3")
                        ? prev : prev.querySelector("h2,h3");
                    if (h && h.innerText.trim()) return h.innerText.trim();
                    prev = prev.previousElementSibling;
                }
                el = el.parentElement;
            }
            return "";
        }
    """)


def get_region_dropdown(page, table_index):
    """
    Find the region dropdown belonging to this pricing table.
    """

    table = get_gpu_table(page, table_index)

    # 1) the table's own pricing section; 2) otherwise the nearest enclosing
    #    element that contains a dropdown (some tables share one region selector)
    own = table.locator("xpath=ancestor::div[contains(@class, 'UAquKe')][1]")
    enclosing = table.locator("xpath=ancestor::*[.//*[@role='combobox']]")
    # nearest first: own section, then enclosing elements from the inside out
    sections = [own] if own.count() else []
    sections += [enclosing.nth(k) for k in range(enclosing.count() - 1, -1, -1)]

    for section in sections:

        dropdowns = section.locator('[role="combobox"]')

        for i in range(dropdowns.count()):
            dropdown = dropdowns.nth(i)

            if dropdown.is_visible() and is_region_dropdown(page, dropdown):
                return dropdown

    raise RuntimeError("GPU region dropdown not found")


def is_region_dropdown(page, dropdown):
    """
    True if the dropdown's options look like regions, e.g. 'Iowa (us-central1)',
    so another selector on the page (such as 'Consumption model') is never used.
    """

    listbox_id = dropdown.get_attribute("aria-controls")

    if not listbox_id:
        return False

    values = page.locator(
        f'[role="listbox"][id="{listbox_id}"] [role="option"][data-value]'
    ).evaluate_all("els => els.map(e => e.getAttribute('data-value'))")

    if not values:
        return True   # options not rendered until opened: cannot tell, accept

    return any(re.search(r"\([a-z]+(-[a-z]+)+\d+\)", v or "") for v in values)


def get_region_listbox(page, dropdown):
    """
    Locate the listbox linked to the dropdown.
    """

    listbox_id = dropdown.get_attribute("aria-controls")

    if not listbox_id:
        raise RuntimeError(
            "Region dropdown has no aria-controls attribute"
        )

    return page.locator(
        f'[role="listbox"][id="{listbox_id}"]'
    ).first


def get_current_region(dropdown):
    """Read the currently selected region."""

    return dropdown.locator(
        '[jsname="Fb0Bif"]'
    ).inner_text().strip()


def open_dropdown(dropdown):
    """Open the dropdown only if it is closed."""

    if dropdown.get_attribute("aria-expanded") != "true":
        dropdown.click(timeout=5000)


def get_regions(page, table_index):
    """Collect every region available in the table's dropdown."""

    dropdown = get_region_dropdown(page, table_index)

    open_dropdown(dropdown)

    listbox = get_region_listbox(page, dropdown)

    listbox.wait_for(
        state="visible",
        timeout=10000
    )

    regions = listbox.locator(
        '[role="option"][data-value]'
    ).evaluate_all("""
        elements => elements.map(
            el => el.getAttribute("data-value")
        )
    """)

    page.keyboard.press("Escape")

    regions = [
        region for region in regions if region
    ]

    return list(dict.fromkeys(regions))


def select_region(page, region, table_index):
    """
    Select a region using the dropdown's linked listbox.
    """

    dropdown = get_region_dropdown(page, table_index)

    current = get_current_region(dropdown)

    if current == region:
        return

    open_dropdown(dropdown)

    listbox = get_region_listbox(page, dropdown)

    # Match the exact data-value, not partial text.
    option = listbox.locator(
        '[role="option"][data-value]'
    ).filter(
        has_text=region
    ).first

    option.wait_for(
        state="attached",
        timeout=10000
    )

    # Scroll the option into the dropdown viewport.
    option.evaluate("""
        el => el.scrollIntoView({
            block: "nearest",
            inline: "nearest"
        })
    """)

    # Avoid Playwright actionability timeouts.
    option.evaluate("el => el.click()")

    # Verify that the selected region changed.
    page.wait_for_function(
        """({id, region}) => {
            const dropdown = Array.from(
                document.querySelectorAll(
                    '[role="combobox"]'
                )
            ).find(
                el => el.getAttribute("aria-controls") === id
            );

            if (!dropdown) return false;

            const label = dropdown.querySelector(
                '[jsname="Fb0Bif"]'
            );

            return label &&
                   label.textContent.trim() === region;
        }""",
        arg={
            "id": dropdown.get_attribute("aria-controls"),
            "region": region
        },
        timeout=10000
    )


def scrape_table(page, region, table_index, table_title):
    """
    Extract the original table values without
    changing the prices or column structure.
    """

    table = get_gpu_table(page, table_index)

    data = table.evaluate("""
        table => {
            const clean = el => el.innerText.trim();

            const headers = Array.from(
                table.querySelectorAll("th")
            ).map(clean);

            const rows = Array.from(
                table.querySelectorAll("tbody tr")
            ).map(tr =>
                Array.from(
                    tr.querySelectorAll("td")
                ).map(clean)
            );

            return {headers, rows};
        }
    """)

    timestamp = datetime.now(
        timezone.utc
    ).isoformat()

    records = []

    for cells in data["rows"]:

        if len(cells) != len(data["headers"]):
            continue

        record = dict(zip(data["headers"], cells))

        records.append({
            "Date Scraped (UTC)": timestamp,
            "Region": region,
            "Pricing Table": table_index,
            "Table Title": table_title,
            **record
        })

    return records


def scrape_region(page, region, table_index, table_title):
    """
    Scrape one region of one table, retrying failed selections.
    """

    for attempt in range(1, MAX_RETRIES + 1):

        try:
            select_region(page, region, table_index)

            # Allow asynchronous pricing updates.
            page.wait_for_timeout(UPDATE_WAIT_MS)

            records = scrape_table(page, region, table_index, table_title)

            if not records:
                raise RuntimeError(
                    "No pricing rows extracted"
                )

            return records

        except Exception as e:
            print(
                f"  Attempt {attempt}/{MAX_RETRIES} "
                f"failed: {e}",
                flush=True
            )

            try:
                page.keyboard.press("Escape")
            except Exception:
                pass

            if attempt < MAX_RETRIES:
                page.wait_for_timeout(1000)

    raise RuntimeError(
        f"Unable to scrape {region} after "
        f"{MAX_RETRIES} attempts"
    )


def load_history():
    """
    Everything collected so far. Each run is ADDED to this file and nothing
    is ever overwritten, so the file keeps the full price history
    (every run is kept, identified by its 'Date Scraped (UTC)' timestamp).
    """

    if not os.path.exists(OUTPUT):
        return pd.DataFrame()

    return pd.read_csv(OUTPUT, encoding="utf-8-sig")


def save(history, records):
    """Write history + this run's rows (called after every region)."""

    pd.concat(
        [history, pd.DataFrame(records)],
        ignore_index=True
    ).to_csv(OUTPUT, index=False, encoding="utf-8-sig")


def main():

    history = load_history()
    print(f"Existing history: {len(history)} rows", flush=True)

    all_records = []
    failed_regions = []
    regions = []

    with sync_playwright() as p:

        browser = p.chromium.launch(
            headless=True
        )

        page = browser.new_page(
            viewport={
                "width": 1920,
                "height": 1080
            },
            locale="en-US"
        )

        page.set_default_timeout(10000)

        print(
            "Opening Google Cloud pricing page...",
            flush=True
        )

        page.goto(
            URL,
            wait_until="domcontentloaded",
            timeout=60000
        )

        page.locator(
            TABLE_SELECTOR
        ).first.wait_for(
            state="attached",
            timeout=30000
        )

        table_indexes = find_gpu_tables(page)

        print(
            f"Found {len(table_indexes)} usable pricing tables.",
            flush=True
        )

        for table_index in table_indexes:

            try:
                title = get_table_title(page, table_index)
                table_regions = get_regions(page, table_index)
            except Exception as e:
                print(f"Table {table_index}: could not read regions - {e}", flush=True)
                failed_regions.append(f"table {table_index}")
                continue

            print(
                f"\n=== Table {table_index} ({title}): "
                f"{len(table_regions)} regions ===",
                flush=True
            )
            regions.extend(table_regions)

            for i, region in enumerate(table_regions, 1):

                start = time.monotonic()

                print(
                    f"[{i}/{len(table_regions)}] "
                    f"Scraping {region}",
                    flush=True
                )

                try:
                    records = scrape_region(
                        page,
                        region,
                        table_index,
                        title
                    )

                    all_records.extend(records)

                    # Save after every successful region (history + this run).
                    save(history, all_records)

                    elapsed = time.monotonic() - start

                    print(
                        f"  SUCCESS: {len(records)} rows "
                        f"({elapsed:.1f}s)",
                        flush=True
                    )

                except Exception as e:

                    failed_regions.append(f"table {table_index}: {region}")

                    print(
                        f"  FAILED: {region} - {e}",
                        flush=True
                    )

        browser.close()

    if not all_records:
        raise RuntimeError(
            "No pricing data extracted"
        )

    df = pd.DataFrame(all_records)

    print("\n========== SCRAPING SUMMARY ==========")
    print(f"Total table/region pairs: {len(regions)}")
    print(f"Tables scraped: {df['Pricing Table'].nunique()}")
    print(f"Successful regions: {df['Region'].nunique()}")
    print(f"Failed regions: {len(failed_regions)}")
    print(f"Total rows: {len(df)}")
    print(f"Output: {OUTPUT}")

    if failed_regions:

        print("\nFailed regions:")

        for region in failed_regions:
            print(f" - {region}")

        raise RuntimeError(
            f"Scraping incomplete: "
            f"{len(failed_regions)} regions failed"
        )

    print("\nAll regions scraped successfully!")


if __name__ == "__main__":
    main()
