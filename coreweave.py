import os
import requests
import pandas as pd
from bs4 import BeautifulSoup
from datetime import datetime
from zoneinfo import ZoneInfo

# 1. Directory & Date Setup
# Work in the folder this script lives in (repo root on GitHub, anywhere locally)
target_folder = os.path.dirname(os.path.abspath(__file__))
os.chdir(target_folder)

today_date = datetime.now(ZoneInfo('Asia/Singapore')).strftime('%Y-%m-%d')
na_csv = 'coreweave_na_pricing_history.csv'
eu_csv = 'coreweave_eu_pricing_history.csv'

# 2. Scrape CoreWeave
coreweave_url = 'https://www.coreweave.com/pricing'
request_headers = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36'
}
coreweave_page = requests.get(coreweave_url, headers=request_headers, timeout=30)
coreweave_page.raise_for_status()
soup = BeautifulSoup(coreweave_page.text, 'html.parser')

# 3. Read the pricing rows, keeping track of which table each row came from.
# The page used to list 12 North America GPU rows then 12 Europe GPU rows, and the
# script split them by position (rows 0-11 / 12-23). Since 1 Dec 2026 rows 12-23
# are CPU instances, so GPU rows are now recognised by their content instead.
GPU_ROW = ('NVIDIA', 'AMD Instinct')

header_container = soup.find('div', class_='table-v2-header')
if header_container is None:
    raise RuntimeError("Pricing table not found - the page layout changed or the site blocked the request.")
headers = [cell.text.strip() for cell in header_container.find_all('div', class_='table-v2-cell')]


def nearest_label(node):
    """Heading or tab text just before a table, used to tell North America from Europe."""
    for prev in node.find_all_previous(['h1', 'h2', 'h3', 'h4', 'h5', 'button']):
        text = prev.get_text(' ', strip=True)
        if text:
            return text
    return ''


# Group rows by the table they sit in (rows that share a parent table container)
groups = {}
for row in soup.find_all('div', class_='table-row-v2'):
    cells = [" ".join(cell.text.split()) for cell in row.find_all('div', class_='table-v2-cell')]
    if len(cells) != len(headers):
        continue
    container = row.find_parent(lambda tag: tag.find('div', class_='table-v2-header') is not None)
    key = id(container)
    if key not in groups:
        groups[key] = {'label': nearest_label(container) if container else '', 'rows': []}
    groups[key]['rows'].append(cells)


def to_df(rows):
    df_t = pd.DataFrame(rows, columns=headers)
    df_t.insert(0, 'Date', today_date)
    return df_t


gpu_blocks, cpu_rows = [], []
for g in groups.values():
    gpu = [r for r in g['rows'] if r[0].startswith(GPU_ROW)]
    cpu_rows += [r for r in g['rows'] if not r[0].startswith(GPU_ROW)]
    if not gpu:
        continue
    # one container may hold both regions back to back: split where the first model repeats
    starts = [i for i, r in enumerate(gpu) if r[0] == gpu[0][0]]
    bounds = starts + [len(gpu)]
    for j in range(len(starts)):
        gpu_blocks.append({'label': g['label'] if len(starts) == 1 else '',
                           'df': to_df(gpu[bounds[j]:bounds[j + 1]])})
    print(f"Table '{g['label'][:50]}': {len(gpu)} GPU rows in {len(starts)} block(s), "
          f"{len(g['rows']) - len(gpu)} other rows")

north_america_coreweave_df = None
europe_coreweave_df = None
for b in gpu_blocks:
    lab = b['label'].lower()
    if 'europe' in lab:
        europe_coreweave_df = b['df']
    elif 'north america' in lab:
        north_america_coreweave_df = b['df']
# Blocks without a region label keep the old order: first = North America, second = Europe
for b in gpu_blocks:
    if b['df'] is north_america_coreweave_df or b['df'] is europe_coreweave_df:
        continue
    if north_america_coreweave_df is None:
        north_america_coreweave_df = b['df']
    elif europe_coreweave_df is None:
        europe_coreweave_df = b['df']

print(f"North America GPU rows: {0 if north_america_coreweave_df is None else len(north_america_coreweave_df)}")
print(f"Europe GPU rows: {0 if europe_coreweave_df is None else len(europe_coreweave_df)}")
if europe_coreweave_df is None:
    print("WARNING: no Europe GPU prices found on the page - Europe file not updated today.")

cpu_coreweave_df = to_df(cpu_rows) if cpu_rows else None

# 5. Check date & append function
def process_csv(df_region, filename):
    already_scraped = False
    if os.path.exists(filename):
        existing_df = pd.read_csv(filename)
        if 'Date' in existing_df.columns and today_date in existing_df['Date'].astype(str).values:
            already_scraped = True

    if not already_scraped:
        if not os.path.exists(filename):
            df_region.to_csv(filename, index=False, mode='w')
            print(f"Created '{filename}' for {today_date}.")
        else:
            df_region.to_csv(filename, index=False, mode='a', header=False)
            print(f"Appended records for {today_date} to '{filename}'.")
    else:
        print(f"Data for {today_date} already exists in '{filename}'. Skipping append.")

# Save the CSVs (GPU rows only in the NA / EU files; CPU instances in their own file)
if north_america_coreweave_df is None:
    raise RuntimeError("No North America GPU rows found - the page layout changed.")
process_csv(north_america_coreweave_df, na_csv)
if europe_coreweave_df is not None:
    process_csv(europe_coreweave_df, eu_csv)
if cpu_coreweave_df is not None:
    process_csv(cpu_coreweave_df, 'coreweave_cpu_pricing_history.csv')

# Display outputs
print(north_america_coreweave_df.head())
