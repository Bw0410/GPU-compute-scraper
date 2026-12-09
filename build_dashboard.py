"""
Build the GPU rental price dashboard data.

Reads every provider CSV in this repo, converts each listing to a price per
GPU-hour, aggregates to one value per product / region / price type / OS / day,
and writes docs/data/series.json for docs/index.html.

Run:  python build_dashboard.py
"""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "docs" / "data"

COLS = ["date", "company", "gpu", "product", "gpu_count", "region",
        "price_type", "os", "price_per_gpu_hr"]

# Main data-centre AI GPUs: selected by default on the page.
MAIN_AI_GPUS = ["GB300", "GB200", "B300", "B200", "GH200", "H200", "H100",
                "A100", "MI355X", "MI300X"]


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
def canonical_gpu(name):
    """Map provider-specific GPU names to one family name."""
    if not isinstance(name, str):
        return None
    s = name.upper().replace("NVIDIA", "").replace("TESLA", "").strip()
    rules = [
        ("GB300", "GB300"), ("GB200", "GB200"), ("GH200", "GH200"),
        ("B300", "B300"), ("B200", "B200"), ("H200", "H200"), ("H100", "H100"),
        ("A100", "A100"), ("MI355X", "MI355X"), ("MI300X", "MI300X"),
        ("MI25", "MI25"), ("L40S", "L40S"), ("L40", "L40"), ("A10G", "A10G"), ("K80", "K80"), ("P40", "P40"), ("P4", "P4"),
        ("A10", "A10"), ("T4G", "T4g"), ("T4", "T4"), ("L4", "L4"),
        ("V100", "V100"), ("P100", "P100"), ("M60", "M60"), ("V620", "V620"),
        ("V710", "V710"), ("RTX PRO 6000", "RTX PRO 6000"),
        ("RTX PRO SERVER 6000", "RTX PRO 6000"), ("RTXPRO", "RTX PRO 6000"),
        ("RTX PRO 4500", "RTX PRO 4500"), ("RTX 6000 ADA", "RTX 6000 Ada"),
        ("RTX A6000", "RTX A6000"), ("RTX 5090", "RTX 5090"),
        ("RTX 4090", "RTX 4090"), ("INFERENTIA2", "Inferentia2"),
        ("INFERENTIA", "Inferentia"), ("TRAINIUM2", "Trainium2"),
        ("TRAINIUM", "Trainium"), ("VERA RUBIN", "Vera Rubin"), ("R100", "Vera Rubin"),
    ]
    for key, fam in rules:
        if key in s:
            return fam
    return name.strip()


def money(x):
    """'$42.00', '$10.63/h', '$0.92 / 1 hour' -> float; anything else -> NaN."""
    if isinstance(x, (int, float, np.floating)):
        return float(x)
    if not isinstance(x, str):
        return np.nan
    m = re.search(r"\$\s*([0-9][0-9,]*\.?[0-9]*)", x)
    return float(m.group(1).replace(",", "")) if m else np.nan


def count_label(n):
    if n is None or (isinstance(n, float) and np.isnan(n)):
        return "?"
    frac = {1/8: "1/8", 1/6: "1/6", 1/4: "1/4", 1/3: "1/3", 1/2: "1/2", 2/3: "2/3"}
    for v, lab in frac.items():
        if abs(n - v) < 1e-6:
            return lab
    return str(int(n)) if float(n).is_integer() else f"{n:g}"


def frame(**kw):
    df = pd.DataFrame(kw)
    for c in COLS:
        if c not in df:
            df[c] = None
    return df[COLS]


# ----------------------------------------------------------------------------
# Providers
# ----------------------------------------------------------------------------
AWS_REGION_NAMES = {
    "us-east-1": "N. Virginia", "us-east-2": "Ohio", "us-west-1": "N. California", "us-west-2": "Oregon",
    "ca-central-1": "Canada", "ca-west-1": "Calgary", "mx-central-1": "Mexico", "sa-east-1": "São Paulo",
    "eu-central-1": "Frankfurt", "eu-central-2": "Zurich", "eu-west-1": "Ireland", "eu-west-2": "London",
    "eu-west-3": "Paris", "eu-north-1": "Stockholm", "eu-south-1": "Milan", "eu-south-2": "Spain",
    "ap-south-1": "Mumbai", "ap-south-2": "Hyderabad", "ap-northeast-1": "Tokyo", "ap-northeast-2": "Seoul",
    "ap-northeast-3": "Osaka", "ap-southeast-1": "Singapore", "ap-southeast-2": "Sydney",
    "ap-southeast-3": "Jakarta", "ap-southeast-4": "Melbourne", "ap-southeast-5": "Malaysia",
    "ap-southeast-7": "Thailand", "ap-east-1": "Hong Kong", "me-south-1": "Bahrain", "me-central-1": "UAE",
    "af-south-1": "Cape Town", "il-central-1": "Tel Aviv",
}
AZURE_REGION_HINTS = {"southeastasia": "Singapore", "eastasia": "Hong Kong"}


def load_aws():
    a = pd.read_csv(ROOT / "AMZN.csv", usecols=[
        "Region", "InstanceType", "OS", "SpotPrice", "Accelerator",
        "AcceleratorCount", "AcceleratorMemory_GiB", "ExtractionDate"])
    # g6f / gr6f hold a fraction of one L4 (24 GB = 22.35 GiB) and report AcceleratorCount 0:
    # work out the fraction from their GPU memory (2.8 GiB = 1/8, 5.6 = 1/4, 11.2 = 1/2)
    frac = a["AcceleratorCount"].eq(0) & a["Accelerator"].astype(str).str.contains("L4") \
        & a["AcceleratorMemory_GiB"].gt(0)
    a.loc[frac, "AcceleratorCount"] = (a.loc[frac, "AcceleratorMemory_GiB"] / 22.3516 * 8).round() / 8
    a = a[a["AcceleratorCount"] > 0].copy()       # vt1 (video transcoding, no GPU) dropped
    a["price"] = a["SpotPrice"] / a["AcceleratorCount"]
    gpu = a["Accelerator"].map(canonical_gpu)
    n = a["AcceleratorCount"]
    return frame(date=a["ExtractionDate"], company="AWS", gpu=gpu,
                 product=a["InstanceType"] + " (" + n.map(count_label) + "× " + gpu + ")",
                 gpu_count=n,
                 region=a["Region"].map(lambda r: f"{r} ({AWS_REGION_NAMES[r]})" if r in AWS_REGION_NAMES else r),
                 price_type="Spot",
                 os=a["OS"], price_per_gpu_hr=a["price"])


# GPUs per Azure VM size, from Azure's published VM size tables.
# Fractions are partitions of one GPU (e.g. NV6ads_A10_v5 = 1/6 of an A10).
AZURE_GPU_COUNT = {
    "Standard_NC8ads_A10_v4": 1/3, "Standard_NC16ads_A10_v4": 2/3, "Standard_NC32ads_A10_v4": 1,
    "Standard_NV6ads_A10_v5": 1/6, "Standard_NV12ads_A10_v5": 1/3, "Standard_NV18ads_A10_v5": 1/2,
    "Standard_NV36ads_A10_v5": 1, "Standard_NV36adms_A10_v5": 1, "Standard_NV72ads_A10_v5": 2,
    "Standard_NC24ads_A100_v4": 1, "Standard_NC48ads_A100_v4": 2, "Standard_NC96ads_A100_v4": 4,
    "Standard_ND96ams_A100_v4": 8, "Standard_ND96amsr_A100_v4": 8,
    "Standard_ND96asr_A100_v4": 8, "Standard_ND96asr_v4": 8,
    "Standard_NC40ads_H100_v5": 1, "Standard_NC80adis_H100_v5": 2, "Standard_NCC40ads_H100_v5": 1,
    "Standard_ND96is_H100_v5": 8, "Standard_ND96is_flex_H100_v5": 8,
    "Standard_ND96is_noIB_H100_v5": 8, "Standard_ND96isf_H100_v5": 8,
    "Standard_ND96isr_H100_v5": 8, "Standard_ND96isrf_H100_v5": 8,
    "Standard_ND96isr_H200_v5": 8, "Standard_ND96isrf_H200_v5": 8,
    "Standard_NV12s_v3": 1, "Standard_NV24s_v3": 2, "Standard_NV48s_v3": 4,
    "Standard_NV4as_v4": 1/8, "Standard_NV8as_v4": 1/4, "Standard_NV16as_v4": 1/2,
    "Standard_NV32as_v4": 1,
    "Standard_ND96is_MI300X_v5": 8, "Standard_ND96isr_MI300X_v5": 8,
    "Standard_NC4as_T4_v3": 1, "Standard_NC8as_T4_v3": 1, "Standard_NC16as_T4_v3": 1,
    "Standard_NC64as_T4_v3": 4,
    "Standard_NC6s_v3": 1, "Standard_NC12s_v3": 2, "Standard_NC24s_v3": 4,
    "Standard_NC24rs_v3": 4, "Standard_ND40rs_v2": 8,
    "Standard_NG8ads_V620_v1": 1/4, "Standard_NG16ads_V620_v1": 1/2,
    "Standard_NG32ads_V620_v1": 1, "Standard_NG32adms_V620": 1,
    "Standard_NV4ads_V710_v5": 1/6, "Standard_NV8ads_V710_v5": 1/3,
    "Standard_NV12ads_V710_v5": 1/2, "Standard_NV24ads_V710_v5": 1,
    "Standard_NV28adms_V710_v5": 1,
    "Standard_ND128isr_NDR_GB200_v6": 4, "Standard_ND128isrf_NDR_GB200_v6": 4,
    # NC RTX PRO 6000 BSE v6: 36/72/144/288 documented by Microsoft (1/4, 1/2, 1, 2 GPUs);
    # 32/64/128/132/256/264 have identical prices to those sizes. 8/16/24 and 320/324/336
    # are left out: GPU count not confirmed.
    **{f"Standard_NC{v}{m}_xl_RTXPRO6000BSE_v6": n
       for v, n in [(32, 1/4), (36, 1/4), (64, 1/2), (72, 1/2), (128, 1), (132, 1),
                    (144, 1), (256, 2), (264, 2), (288, 2)]
       for m in ("ds", "lds")},
    # older generations
    "Standard_NC6_Promo": 1, "Standard_NC12_Promo": 2, "Standard_NC24_Promo": 4,
    "Standard_NC24r_Promo": 4,                                    # K80
    "Standard_NV6_Promo": 1, "Standard_NV12_Promo": 2, "Standard_NV24_Promo": 4,
    "Standard_NV6s_v2": 1, "Standard_NV12s_v2": 2, "Standard_NV24s_v2": 4,  # M60
    "Standard_ND40s_v2": 8,                                       # V100
    "Standard_NV4ahs_v4": 1/8, "Standard_NV8ahs_v4": 1/4, "Standard_NV16ahs_v4": 1/2,
    "Standard_NV32ahs_v4": 1,                                     # MI25
}


def load_azure():
    z = pd.read_csv(ROOT / "AZURE.csv", usecols=[
        "Region", "InstanceType", "OS", "LowPriorityPrice", "OnDemandPrice",
        "SpotPrice", "Accelerator", "ExtractionDate"])
    z["n"] = z["InstanceType"].map(AZURE_GPU_COUNT)
    unmapped = sorted(z.loc[z["n"].isna(), "InstanceType"].unique())
    if unmapped:
        print(f"  Azure: no GPU count for {len(unmapped)} sizes (skipped):", ", ".join(unmapped[:8]), "...")
    z = z[z["n"].notna()]
    # placeholder prices Azure publishes for a few days when a region launches
    # (e.g. $0.01 for an 8-GPU VM in eastus3 on 1 Dec 2026)
    for col in ["OnDemandPrice", "SpotPrice", "LowPriorityPrice"]:
        z.loc[z[col] <= 0.02, col] = np.nan
    # Older rows of some sizes have no Accelerator value (the scraper learned them on
    # 8 Dec 2026): take the GPU from newer rows of the same size, else from the size name.
    known = z.dropna(subset=["Accelerator"]).drop_duplicates("InstanceType") \
        .set_index("InstanceType")["Accelerator"]
    gpu = z["Accelerator"].fillna(z["InstanceType"].map(known)) \
        .fillna(z["InstanceType"]).map(canonical_gpu)
    prod = z["InstanceType"].str.replace("Standard_", "", regex=False) + \
        " (" + z["n"].map(count_label) + "× " + gpu + ")"
    # a spot price identical to on-demand means no real spot offer was published
    z.loc[np.isclose(z["SpotPrice"], z["OnDemandPrice"]), "SpotPrice"] = np.nan
    parts = []
    for col, label in [("OnDemandPrice", "On-demand"), ("SpotPrice", "Spot"),
                       ("LowPriorityPrice", "Low-priority")]:
        parts.append(frame(date=z["ExtractionDate"], company="Azure", gpu=gpu,
                           product=prod, gpu_count=z["n"],
                           region=z["Region"].map(lambda r: f"{r} ({AZURE_REGION_HINTS[r]})" if r in AZURE_REGION_HINTS else r),
                           price_type=label, os=z["OS"],
                           price_per_gpu_hr=z[col] / z["n"]))
    return pd.concat(parts)


def load_oci():
    o = pd.read_csv(ROOT / "OCI.csv")
    # Before 9 Dec 2026 the scraper sometimes recorded a software licence or on-premises
    # price (e.g. NVIDIA AI Enterprise $2.50) instead of the GPU rental price: drop those rows.
    wrong = o["GpuProductName"].astype(str).str.contains(
        "NVIDIA AI Enterprise|Cloud@Customer|Resource Commit", case=False, regex=True)
    if wrong.any():
        print(f"  OCI: dropped {wrong.sum()} rows priced from licence/on-prem products")
    o = o[~wrong]
    gpu = o["Accelerator"].map(canonical_gpu)
    n = o["AcceleratorCount"]
    prod = o["InstanceType"] + " (" + n.map(count_label) + "× " + o["Accelerator"] + ")"
    parts = []
    for col, label in [("PricePerGPU_hr_USD", "On-demand"), ("SpotPricePerGPU_hr_USD", "Spot")]:
        parts.append(frame(date=o["ExtractionDate"], company="Oracle (OCI)", gpu=gpu,
                           product=prod, gpu_count=n, region="Global",
                           price_type=label, os=o["OS"], price_per_gpu_hr=o[col]))
    return pd.concat(parts)


def load_coreweave(path, region):
    c = pd.read_csv(ROOT / path)
    c = c[c["GPU Model"].str.contains("NVIDIA|AMD Instinct", na=False)].copy()
    c["n"] = pd.to_numeric(c["GPU Count"].astype(str).str.extract(r"^(\d+)")[0], errors="coerce")
    c = c[c["n"] > 0]
    name = c["GPU Model"].str.replace("NVIDIA ", "", regex=False)
    gpu = c["GPU Model"].map(canonical_gpu)
    prod = name + " (" + c["n"].map(count_label) + "×)"
    inf_col = [x for x in c.columns if x.startswith("Inference Single GPU")][0]
    parts = [
        frame(date=c["Date"], company="CoreWeave", gpu=gpu, product=prod, gpu_count=c["n"],
              region=region, price_type="On-demand", os="Linux",
              price_per_gpu_hr=c["On-Demand Price (Per Hour)"].map(money) / c["n"]),
        frame(date=c["Date"], company="CoreWeave", gpu=gpu, product=prod, gpu_count=c["n"],
              region=region, price_type="Spot", os="Linux",
              price_per_gpu_hr=c["Spot Price (Per Hour)"].map(money) / c["n"]),
        frame(date=c["Date"], company="CoreWeave", gpu=gpu,
              product=name + " (inference, 1 GPU)", gpu_count=1, region=region,
              price_type="Inference (single GPU)", os="Linux",
              price_per_gpu_hr=c[inf_col].map(money)),
    ]
    return pd.concat(parts)


def load_spheron():
    s = pd.read_csv(ROOT / "spheron_pricing_history.csv")
    gpu = s["GPU"].map(canonical_gpu)
    prod = s["GPU"] + " (per GPU)"
    return pd.concat([
        frame(date=s["Date"], company="Spheron", gpu=gpu, product=prod, gpu_count=1,
              region="Global", price_type="On-demand", os="Linux",
              price_per_gpu_hr=s["OnDemandPriceUSD_perGPUhr"]),
        frame(date=s["Date"], company="Spheron", gpu=gpu, product=prod, gpu_count=1,
              region="Global", price_type="Spot", os="Linux",
              price_per_gpu_hr=s["SpotPriceUSD_perGPUhr"]),
    ])


def load_verda():
    v = pd.read_csv(ROOT / "verda_pricing_history.csv")
    m = v["Hardware"].str.extract(r"^(\d+)x\s+(.*)$")
    v["n"] = pd.to_numeric(m[0], errors="coerce")
    v["name"] = m[1]
    v = v[v["n"].notna()]          # drops AI-model token price rows
    gpu = v["name"].map(canonical_gpu)
    prod = v["Hardware"]
    return pd.concat([
        frame(date=v["Date"], company="Verda", gpu=gpu, product=prod, gpu_count=v["n"],
              region="Global", price_type="On-demand", os="Linux",
              price_per_gpu_hr=v["Price"].map(money) / v["n"]),
        frame(date=v["Date"], company="Verda", gpu=gpu, product=prod, gpu_count=v["n"],
              region="Global", price_type="Spot", os="Linux",
              price_per_gpu_hr=v["Spot price"].map(money) / v["n"]),
    ])


# Google machine series -> GPU, for tables that don't name the GPU in a column
GOOGLE_SERIES_GPU = [
    (r"^a4x", "GB200"), (r"^a4-", "B200"), (r"^a3-ultragpu", "H200"), (r"^a3-", "H100"),
    (r"^a2-", "A100"), (r"^g4-", "RTX PRO 6000"), (r"^g2-", "L4"),
]


def google_gpu(row):
    if isinstance(row.get("GPU"), str) and row["GPU"].strip():
        return canonical_gpu(row["GPU"])
    mt = str(row.get("Machine type", "")).lower()
    return next((g for pat, g in GOOGLE_SERIES_GPU if re.match(pat, mt)), None)


def google_count(row):
    # "GPUs: 8", or a fraction of one GPU such as "GPUs: 1/8" (G4 RTX PRO 6000 sizes)
    m = re.search(r"GPUs?:\s*(\d+)(?:\s*/\s*(\d+))?", str(row.get("Components", "")))
    if m:
        return float(m.group(1)) / (float(m.group(2)) if m.group(2) else 1.0)
    for col in row.index:
        if "gpu" in col.lower() and ("count" in col.lower() or col.strip().lower() == "gpus"):
            n = pd.to_numeric(str(row[col]).split()[0], errors="coerce")
            if n == n:
                return float(n)
    m = re.search(r"-(\d+)g$", str(row.get("Machine type", "")))
    return float(m.group(1)) if m else np.nan


def load_google():
    g = pd.read_csv(ROOT / "google_cloud_gpu_pricing.csv", encoding="utf-8-sig")
    g.columns = [re.sub(r"\s+", " ", c).replace("info", "").strip() for c in g.columns]
    raw = g
    g = g[g["Machine type"].notna() & g["Machine type"].astype(str).str.contains(r"\d")].copy()
    g["gpu"] = g.apply(google_gpu, axis=1)
    g["n"] = g.apply(google_count, axis=1)
    g = g[g["gpu"].notna() & (g["n"] > 0)]
    g["date"] = pd.to_datetime(g["Date Scraped (UTC)"], utc=True, format="mixed").dt.strftime("%Y-%m-%d")
    prod = g["Machine type"] + " (" + g["n"].map(count_label) + "× " + g["gpu"] + ")"

    def col(*words):
        return next((c for c in g.columns if all(w.lower() in c.lower() for w in words)), None)

    # on-demand column is exactly "Price (USD)" (plus footnote marks), not "DWS ... price (USD)"
    on_demand = next((c for c in g.columns if c.startswith("Price (USD)")), None)
    price_cols = {
        on_demand: "On-demand",
        col("Flexible CUD", "1 Year"): "1-year commitment",
        col("Flexible CUD", "3 Year"): "3-year commitment",
        # B200 (A4) and some A3 machines are only sold through Dynamic Workload Scheduler
        col("DWS Flex-start"): "DWS Flex-start",
        col("DWS Calendar"): "DWS Calendar mode",
    }
    parts = []
    for c, label in price_cols.items():
        if c is None:
            print("  Google: missing price column for", label)
            continue
        parts.append(frame(date=g["date"], company="Google Cloud", gpu=g["gpu"], product=prod,
                           gpu_count=g["n"], region=g["Region"], price_type=label,
                           os="Linux", price_per_gpu_hr=g[c].map(money) / g["n"]))

    # "GPU Attachment pricing" table: GPUs attached to general-purpose (N1) VMs, priced per GPU
    a = raw[raw["Model"].notna()].copy() if "Model" in raw else raw.iloc[0:0]
    if len(a):
        a["date"] = pd.to_datetime(a["Date Scraped (UTC)"], utc=True, format="mixed").dt.strftime("%Y-%m-%d")
        gpu = a["Model"].map(canonical_gpu)
        prod = a["Model"].str.replace("NVIDIA ", "", regex=False) + " (attached to N1 VM, per GPU)"
        att_cols = {"GPU price": "On-demand", "1 year commitment": "1-year commitment",
                    "3 year commitment": "3-year commitment"}
        for key, label in att_cols.items():
            c = next((c for c in a.columns if c.lower().startswith(key.lower())), None)
            if c is None:
                continue
            parts.append(frame(date=a["date"], company="Google Cloud", gpu=gpu, product=prod,
                               gpu_count=1, region=a["Region"], price_type=label, os="Linux",
                               price_per_gpu_hr=a[c].map(money)))
    return pd.concat(parts)


LOADERS = [
    ("AWS", load_aws), ("Azure", load_azure), ("Oracle (OCI)", load_oci),
    ("CoreWeave NA", lambda: load_coreweave("coreweave_na_pricing_history.csv", "North America")),
    # coreweave_eu_pricing_history.csv is not loaded: its GPU rows were an exact copy of the
    # North America rows every day (the page showed the same table twice), and CoreWeave's
    # pricing page has had one price list with no region option since 1 Dec 2026.
    ("Spheron", load_spheron), ("Verda", load_verda), ("Google Cloud", load_google),
]


# ----------------------------------------------------------------------------
# Build
# ----------------------------------------------------------------------------
def main():
    frames = []
    for name, fn in LOADERS:
        try:
            df = fn()
            print(f"{name}: {len(df):,} rows")
            frames.append(df)
        except Exception as e:                       # one broken source must not stop the page
            print(f"{name}: FAILED ({e})")
    df = pd.concat(frames, ignore_index=True)

    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    df["price_per_gpu_hr"] = pd.to_numeric(df["price_per_gpu_hr"], errors="coerce")
    df = df.dropna(subset=["date", "gpu", "price_per_gpu_hr"])
    df = df[df["price_per_gpu_hr"] > 0]
    df["os"] = df["os"].fillna("Linux")

    keys = ["company", "gpu", "product", "gpu_count", "region", "price_type", "os"]
    # one value per series per day (AWS: median across availability zones)
    daily = df.groupby(keys + ["date"], as_index=False)["price_per_gpu_hr"].median()

    dates = pd.date_range(daily["date"].min(), daily["date"].max(), freq="D").strftime("%Y-%m-%d").tolist()
    idx = {d: i for i, d in enumerate(dates)}

    series = []
    for k, grp in daily.groupby(keys, sort=True):
        vals = [None] * len(dates)
        for d, p in zip(grp["date"], grp["price_per_gpu_hr"]):
            vals[idx[d]] = float(f"{p:.5g}")
        rec = dict(zip(["c", "g", "p", "n", "r", "t", "o"], k))
        rec["n"] = float(rec["n"])
        rec["v"] = vals
        series.append(rec)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "dates": dates,
        "main_gpus": MAIN_AI_GPUS,
        "series": series,
    }
    out = OUT_DIR / "series.json"
    out.write_text(json.dumps(payload, separators=(",", ":")))
    print(f"\n{len(series):,} series, {len(dates)} days -> {out} "
          f"({out.stat().st_size/1e6:.1f} MB)")


if __name__ == "__main__":
    main()
