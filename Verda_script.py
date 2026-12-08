import os
import sys
import requests
import pandas as pd
from io import StringIO
from datetime import datetime
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup

VERDA_URL = 'https://verda.com/pricing'
CSV_FILE = 'verda_pricing_history.csv'
SECTION_ID = 'gpu-instances'          # <h2 id="gpu-instances"> GPU instances </h2>
SECTION_TEXT = 'gpu instances'
EXPECTED_COLS = ['Hardware', 'CPUs', 'RAM', 'GPU VRAM', 'Price', 'Spot price']

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36'
}


# ==============================================================================
# SCRAPING HELPERS
# ==============================================================================
def find_gpu_table(html):
    """Return the <table> that sits under the 'GPU instances' heading."""
    soup = BeautifulSoup(html, 'html.parser')

    # 1) Look for the heading by id, then fall back to matching its text
    heading = soup.find(id=SECTION_ID)
    if heading is None:
        for h in soup.find_all(['h1', 'h2', 'h3', 'h4']):
            if h.get_text(strip=True).lower() == SECTION_TEXT:
                heading = h
                break

    if heading is not None:
        print(f"Found heading: '{heading.get_text(strip=True)}'")
        table = heading.find_next('table')
        if table is not None:
            return table
        print("Heading found but no table after it.")
    else:
        print("WARNING: 'GPU instances' heading not found.")

    # 2) Last resort: any table whose header row contains 'GPU VRAM'
    for table in soup.find_all('table'):
        header_text = ' '.join(th.get_text(strip=True) for th in table.find_all('th'))
        if 'GPU VRAM' in header_text:
            print("Using fallback: first table with a 'GPU VRAM' column.")
            return table

    return None


def parse_gpu_table(html):
    """Turn the page HTML into a clean DataFrame of GPU instances."""
    table = find_gpu_table(html)
    if table is None:
        raise RuntimeError("Could not find the GPU instances table - the page layout may have changed again.")

    df = pd.read_html(StringIO(str(table)))[0]
    df.columns = [str(c).strip() for c in df.columns]

    missing = [c for c in EXPECTED_COLS if c not in df.columns]
    if missing:
        raise RuntimeError(f"GPU table is missing expected columns: {missing}. Found: {list(df.columns)}")

    if df.empty:
        raise RuntimeError("GPU table was found but has no rows.")

    return df


def scrape_gpu_table(url=VERDA_URL):
    page = requests.get(url, headers=HEADERS, timeout=30)
    page.raise_for_status()
    return parse_gpu_table(page.text)


# ==============================================================================
# MAIN
# ==============================================================================
def main():
    # Work in the folder this script lives in (repo root on GitHub, anywhere locally)
    target_folder = os.path.dirname(os.path.abspath(__file__))
    os.chdir(target_folder)
    print(f"Active working directory set to: {os.getcwd()}")

    today_date = datetime.now(ZoneInfo('Asia/Singapore')).strftime('%Y-%m-%d')

    existing_df = None
    if os.path.exists(CSV_FILE):
        existing_df = pd.read_csv(CSV_FILE)
        if 'Date' in existing_df.columns and today_date in existing_df['Date'].astype(str).values:
            print(f"Data for today ({today_date}) already exists in '{CSV_FILE}'. Skipping scrape.")
            print(existing_df.head())
            return

    print(f"New date detected ({today_date}). Scraping data...")
    new_df = scrape_gpu_table()
    new_df.insert(0, 'Date', today_date)

    if existing_df is None:
        new_df.to_csv(CSV_FILE, index=False)
        print(f"Created '{CSV_FILE}' with {len(new_df)} rows for {today_date}.")
    else:
        # concat lines columns up by name, so a changed layout can't shift data into the wrong column
        combined = pd.concat([existing_df, new_df], ignore_index=True)
        combined.to_csv(CSV_FILE, index=False)
        print(f"Appended {len(new_df)} rows for {today_date} to '{CSV_FILE}'.")

    verda_df = [pd.read_csv(CSV_FILE)]
    print(verda_df[0].tail(len(new_df)))


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        print(f"ERROR: {e}")
        sys.exit(1)
