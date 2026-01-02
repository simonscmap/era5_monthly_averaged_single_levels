import argparse
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from tqdm.auto import tqdm

from era5_monthly_single_level import get_era5_monthly_single_level, grib_to_parquet


@dataclass(frozen=True)
class YM:
    y: int
    m: int

    @property
    def year_str(self) -> str:
        return f"{self.y:04d}"

    @property
    def month_str(self) -> str:
        return f"{self.m:02d}"

    @property
    def yyyymm(self) -> str:
        return f"{self.y:04d}-{self.m:02d}"


def parse_ym(s: str) -> YM:
    # accepts "YYYY-MM" or "YYYY-M"
    parts = s.strip().split("-")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError("Expected YYYY-MM (e.g., 2025-11)")
    y = int(parts[0])
    m = int(parts[1])
    if m < 1 or m > 12:
        raise argparse.ArgumentTypeError("Month must be 1..12")
    return YM(y, m)


def iter_months(start: YM, end: YM):
    # inclusive iteration from start..end
    d0 = date(start.y, start.m, 1)
    d1 = date(end.y, end.m, 1)
    if d0 > d1:
        raise ValueError(f"start {start.yyyymm} is after end {end.yyyymm}")

    y, m = start.y, start.m
    while True:
        yield YM(y, m)
        if y == end.y and m == end.m:
            break
        m += 1
        if m == 13:
            m = 1
            y += 1


def main():
    p = argparse.ArgumentParser(
        description="Download ERA5 monthly averaged single levels (GRIB) and convert to Parquet."
    )

    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--ym", type=parse_ym, help="Single month in YYYY-MM (e.g., 2025-11)")
    mode.add_argument("--range", nargs=2, metavar=("START", "END"), help="Inclusive range YYYY-MM YYYY-MM")

    p.add_argument(
        "--base-folder",
        default="data/era5_monthly_averaged_single_level",
        help="Base folder containing raw/ and rep/ subfolders",
    )
    p.add_argument(
        "--stem-prefix",
        default="tblERA5_monthly_averaged_single_level",
        help="Filename prefix (stem) used for outputs",
    )
    p.add_argument(
        "--skip-existing",
        action="store_true",
        help="Skip download/parquet if target files already exist",
    )
    p.add_argument(
        "--canonical-time",
        default="month_start",
        choices=["month_start", "day_start", "valid_time"],
        help="Passed to grib_to_parquet()",
    )

    args = p.parse_args()

    base = Path(args.base_folder)
    raw_dir = base / "raw"
    rep_dir = base / "rep"
    raw_dir.mkdir(parents=True, exist_ok=True)
    rep_dir.mkdir(parents=True, exist_ok=True)

    if args.ym:
        months = [args.ym]
    else:
        start = parse_ym(args.range[0])
        end = parse_ym(args.range[1])
        months = list(iter_months(start, end))

    for ym in tqdm(months, desc="ERA5 monthly"):
        stem = f"{args.stem_prefix}_{ym.year_str}_{ym.month_str}"
        raw_grib_path = raw_dir / f"{stem}.grib"
        parquet_path = rep_dir / f"{stem}.parquet"

        # download
        if (not args.skip_existing) or (not raw_grib_path.exists()):
            get_era5_monthly_single_level(
                year=ym.year_str,
                month=ym.month_str,
                output_path=str(raw_grib_path),
            )

        # parquet
        if (not args.skip_existing) or (not parquet_path.exists()):
            grib_to_parquet(
                input_grib_path=str(raw_grib_path),
                output_parquet_path=str(parquet_path),
                canonical_time=args.canonical_time,
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())


"""
Example Usages

Single month:
python era5_monthly_cli.py --ym 2025-11 --skip-existing

Range (inclusive):
python era5_monthly_cli.py --range 2024-01 2024-12 --skip-existing


Custom output location:
python era5_monthly_cli.py --range 2020-01 2020-12 --base-folder /data/era5_monthly --skip-existing
"""