import numpy as np
import pandas as pd
import cfgrib
from pathlib import Path


def grib_metadata(grib_path: str, show_sample_stats: bool = False):
    """Print summary metadata about a GRIB file using cfgrib."""

    dsets = cfgrib.open_datasets(grib_path, backend_kwargs={"indexpath": ""})

    ds_rows = []
    var_rows = []

    def _spacing(arr):
        arr = np.asarray(arr, dtype="float64")
        if arr.size < 2:
            return np.nan
        # spacing might be negative if latitude is descending
        return float(np.round(np.abs(arr[1] - arr[0]), 12))

    for ds_i, ds in enumerate(dsets):
        # --- grid / coords ---
        if "latitude" in ds.coords and "longitude" in ds.coords:
            lat = ds["latitude"].values
            lon = ds["longitude"].values
            nlat, nlon = lat.size, lon.size
            dlat, dlon = _spacing(lat), _spacing(lon)
            bbox = (float(np.min(lat)), float(np.max(lat)), float(np.min(lon)), float(np.max(lon)))
        else:
            lat = lon = None
            nlat = nlon = None
            dlat = dlon = np.nan
            bbox = (np.nan, np.nan, np.nan, np.nan)

        # --- time-like coords ---
        time_val = ds.coords.get("time", None)
        step_val = ds.coords.get("step", None)
        valid_val = ds.coords.get("valid_time", None)

        def _as_scalar(c):
            if c is None:
                return None
            try:
                return c.values.item()
            except Exception:
                try:
                    return c.values
                except Exception:
                    return None

        time_scalar = _as_scalar(time_val)
        step_scalar = _as_scalar(step_val)
        valid_scalar = _as_scalar(valid_val)

        # --- dataset attrs (common GRIB info) ---
        attrs = ds.attrs or {}
        ds_rows.append({
            "dataset_i": ds_i,
            "grid_nlat": nlat,
            "grid_nlon": nlon,
            "dlat_deg": dlat,
            "dlon_deg": dlon,
            "lat_min": bbox[0],
            "lat_max": bbox[1],
            "lon_min": bbox[2],
            "lon_max": bbox[3],
            "time": time_scalar,
            "step": step_scalar,
            "valid_time": valid_scalar,
            "GRIB_edition": attrs.get("GRIB_edition"),
            "GRIB_centre": attrs.get("GRIB_centre"),
            "GRIB_centreDescription": attrs.get("GRIB_centreDescription"),
            "Conventions": attrs.get("Conventions"),
            "institution": attrs.get("institution"),
        })

        # --- per-variable metadata ---
        for v in ds.data_vars:
            da = ds[v]
            vattrs = da.attrs or {}

            row = {
                "dataset_i": ds_i,
                "grid": f"{nlat}x{nlon}" if nlat and nlon else "unknown",
                "xarray_var": v,
                "shortName": vattrs.get("GRIB_shortName", v),
                "longName": vattrs.get("GRIB_name") or vattrs.get("long_name") or vattrs.get("GRIB_cfName"),
                "cfName": vattrs.get("GRIB_cfName"),
                "units": vattrs.get("units") or vattrs.get("GRIB_units"),
                "paramId": vattrs.get("GRIB_paramId"),
                # these often exist depending on the message
                "typeOfLevel": vattrs.get("GRIB_typeOfLevel"),
                "level": vattrs.get("GRIB_level"),
                "stepType": vattrs.get("GRIB_stepType"),
                "dataType": vattrs.get("GRIB_dataType"),
                "gridType": vattrs.get("GRIB_gridType"),
            }

            if show_sample_stats:
                # quick sanity check stats (can be slow for big arrays)
                arr = da.values
                row["nan_frac"] = float(np.isnan(arr).mean()) if np.issubdtype(arr.dtype, np.floating) else np.nan
                try:
                    row["min"] = float(np.nanmin(arr))
                    row["max"] = float(np.nanmax(arr))
                except Exception:
                    row["min"] = row["max"] = np.nan

            var_rows.append(row)

    ds_df = pd.DataFrame(ds_rows).sort_values("dataset_i")
    var_df = pd.DataFrame(var_rows).sort_values(["dataset_i", "xarray_var"])

    print("\n--- GRIB dataset groups (by cfgrib.open_datasets) ---")
    print(ds_df.to_string(index=False))

    print("\n--- Variables (short/long names + extras) ---")
    print(var_df.to_string(index=False))
    return ds_df, var_df


def cleanup_cfgrib_idx(grib_path: str):
    p = Path(grib_path)
    for idx in p.parent.glob(p.name + "*.idx"):
        idx.unlink(missing_ok=True)