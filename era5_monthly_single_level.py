import cdsapi
from pathlib import Path
import cfgrib
import pandas as pd
import matplotlib.pyplot as plt
import hashlib
import numpy as np
from tqdm.auto import tqdm

import grib_utils as gu


def get_era5_monthly_single_level(year: str, month: str, output_path: str):
    """
    Downloads ERA5 monthly single level data for the specified year, month.
    https://cds.climate.copernicus.eu/datasets/reanalysis-era5-single-levels-monthly-means?tab=overview
    https://doi.org/10.24381/cds.f17050d7

    Parameters:
    year (str): The year for which to download the data (e.g., "2024").
    month (str): The month for which to download the data (e.g., "01").
    output_path (str): The file path where the downloaded data will be saved.
    """

    dataset = "reanalysis-era5-single-levels-monthly-means"
    request = {
        "product_type": ["monthly_averaged_reanalysis"],
        "variable": [
            "10m_u_component_of_wind",
            "10m_v_component_of_wind",
            "2m_dewpoint_temperature",
            "2m_temperature",
            "mean_sea_level_pressure",
            "sea_surface_temperature",
            "surface_pressure",
            "total_precipitation",
            "mean_total_precipitation_rate",
            "cloud_base_height",
            "total_cloud_cover",
            "downward_uv_radiation_at_the_surface",
            "top_net_solar_radiation",
            "top_net_thermal_radiation",
            "uv_visible_albedo_for_direct_radiation",

            ## Below are some additional variables that can be included if needed
            ## wave data has different spatial resolution (0.5 degrees), skip
            # "mean_wave_direction",
            # "mean_wave_period",
            # "significant_height_of_combined_wind_waves_and_swell",
        ],
        "year": [year],
        "month": [month],
        "time": ["00:00"],
        "data_format": "grib",
        "download_format": "unarchived"
    }

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    client = cdsapi.Client()
    client.retrieve(dataset, request).download(output_path)

    meta_ds_df, meta_var_df = gu.grib_metadata(grib_path=output_path, show_sample_stats=True)
    meta_ds_df.to_csv(Path(output_path).with_name("metadata_dataset.csv"), index=False)
    meta_var_df.to_csv(Path(output_path).with_name("metadata_vars.csv"), index=False)
    return


def grib_to_parquet(input_grib_path: str, output_parquet_path: str, canonical_time: str = "month_start"):
    """
    Split GRIB -> Parquet by *exact* lat/lon grid.
    Output schema per parquet:
        time, lat, lon, <var_1>, <var_2>, ... <var_n>

    canonical_time:
      - "month_start": force all records to month start 00:00 (best for monthly-means)
      - "day_start":   floor to day (00:00)
      - "valid_time":  keep computed valid_time as-is
    """
    def grid_id_from_ds(ds) -> str:
        lat = np.asarray(ds["latitude"].values, dtype="float64")
        lon = np.asarray(ds["longitude"].values, dtype="float64")
        h = hashlib.md5()
        h.update(lat.tobytes())
        h.update(lon.tobytes())
        short = h.hexdigest()[:10]
        return f"_{lat.size}x{lon.size}_{short}"

    def compute_valid_time(df: pd.DataFrame) -> pd.Series:
        if "valid_time" in df.columns:
            return pd.to_datetime(df["valid_time"])
        if "time" in df.columns and "step" in df.columns:
            try:
                return pd.to_datetime(df["time"] + df["step"])
            except Exception:
                return pd.to_datetime(df["time"])
        if "time" in df.columns:
            return pd.to_datetime(df["time"])
        raise ValueError("No time/valid_time coordinate found to build output 'time' column.")

    def canonicalize_time(t: pd.Series) -> pd.Series:
        t = pd.to_datetime(t)
        if canonical_time == "month_start":
            # e.g., 2025-11-01 00:00 and 2025-11-01 06:00 -> 2025-11-01 00:00
            return t.dt.to_period("M").dt.to_timestamp()
        if canonical_time == "day_start":
            return t.dt.floor("D")
        if canonical_time == "valid_time":
            return t
        raise ValueError(f"Unknown canonical_time={canonical_time!r}")

    out_base = Path(output_parquet_path)
    out_dir = out_base.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    base_stem = out_base.stem

    dsets = cfgrib.open_datasets(input_grib_path, backend_kwargs={"indexpath": ""})
    groups: dict[str, list[pd.DataFrame]] = {}

    for ds in dsets:
        if "latitude" not in ds.coords or "longitude" not in ds.coords:
            continue
        gid = grid_id_from_ds(ds)
        df = ds.to_dataframe().reset_index()
        df["time"] = canonicalize_time(compute_valid_time(df))
        drop_cols = [
            "step", "number", "valid_time",
            "surface", "meanSea", "heightAboveGround", "isobaricInhPa",
        ]
        df = df.drop(columns=[c for c in drop_cols if c in df.columns], errors="ignore")
        needed = ["time", "latitude", "longitude"]
        missing = [c for c in needed if c not in df.columns]
        if missing:
            raise ValueError(f"Missing required columns {missing} in dataframe derived from GRIB dataset.")
        df = df.rename(columns={"latitude": "lat", "longitude": "lon"})
        df["lon"] = df["lon"].astype("float64")
        df["lon"] = np.where(df["lon"] > 180.0, df["lon"] - 360.0, df["lon"])
        df = df.set_index(["time", "lat", "lon"]).sort_index()
        # after time canonicalization, some rows can collide -> dedupe deterministically
        if not df.index.is_unique:
            df = df.groupby(level=[0, 1, 2]).first()
        groups.setdefault(gid, []).append(df)

    outputs: dict[str, str] = {}

    for gid, dfs in groups.items():
        wide = pd.concat(dfs, axis=1)
        wide = wide.loc[:, ~wide.columns.duplicated()]
        wide = wide.reset_index()
        wide = wide.sort_values(["time", "lat", "lon"]).reset_index(drop=True)
        if len(groups.keys()) == 1:
            gid = ""
        out_path = out_dir / f"{base_stem}{gid}.parquet"
        wide.to_parquet(out_path, index=False)
        outputs[gid] = str(out_path)    
    return outputs


def simple_map(fname, var_name="tp"):
    df = pd.read_parquet(fname)
    lon = df.lon.unique()
    lat = df.lat.unique()
    data = df[var_name].values.reshape(len(lat), len(lon))
    plt.imshow(data, extent=(lon.min(), lon.max(), lat.min(), lat.max()), vmin=np.nanpercentile(data, 5), vmax=np.nanpercentile(data, 95), origin="lower")
    plt.colorbar()
    plt.title(f"ERA5: {var_name}")
    plt.xlabel("Longitude")
    plt.ylabel("Latitude")
    plt.show()


def get_era5_and_process(year, month):
    base_folder = "data/era5_monthly_averaged_single_level"
    stem = f"tblERA5_monthly_averaged_single_level_{year}_{month}"
    raw_grib_path = f"{base_folder}/raw/{stem}.grib"
    parquet_path = f"{base_folder}/rep/{stem}.parquet"

    get_era5_monthly_single_level(year=year, month=month, output_path=raw_grib_path)
    paths = grib_to_parquet(input_grib_path=raw_grib_path, output_parquet_path=parquet_path)
    return paths


if __name__ == "__main__":
    sanity_check_plotting = False
    years = [f"{year:04d}" for year in range(1940, 2026)]
    months = [f"{month:02d}" for month in range(1, 13)]
    for year in years[-1:]:
        for month in months[-2:-1]:

            paths = get_era5_and_process(year, month)
            if sanity_check_plotting:
                for grid_id, p in paths.items():
                    df = pd.read_parquet(p)
                    for v in tqdm(df.columns, desc="Sanity check: plotting variables"):
                        if v in ["time", "lat", "lon"]:
                            continue
                        simple_map(p, var_name=v)
