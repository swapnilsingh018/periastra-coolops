"""Global AI Data-Center Hub 8,760-Hour Climate, Wet-Bulb & Time-of-Use (TOU) Tariff Profiles."""

from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass
from typing import Dict, List


@dataclass(frozen=True)
class DataCenterHub:
    hub_id: str
    name: str
    region: str
    t_mean_c: float           # Annual mean dry-bulb temperature (C)
    t_seasonal_amp_c: float   # Seasonal half-swing (C)
    t_diurnal_amp_c: float    # Daily half-swing (C)
    rh_mean: float            # Mean relative humidity (0..1)
    tou_offpeak_usd: float    # Off-peak electricity tariff ($/kWh, 22:00-06:00)
    tou_mid_usd: float        # Mid-peak electricity tariff ($/kWh)
    tou_peak_usd: float       # Peak electricity tariff ($/kWh, 13:00-20:00)
    summer_peak_mult: float   # Extra summer peak scarcity multiplier (e.g. ERCOT)
    grid_gco2_kwh: float      # Grid carbon intensity (gCO2e / kWh)
    demand_charge_kw_mo: float  # Monthly peak demand charge ($/kW-month)

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class HourlyEnvironment:
    hour_of_year: int
    day_of_year: int
    hour_of_day: int
    t_amb_c: float
    t_wb_c: float
    elec_price_kwh: float
    grid_gco2_kwh: float
    is_peak_tou: bool


DATA_CENTER_HUBS: Dict[str, DataCenterHub] = {
    "ercot_west_tx": DataCenterHub(
        hub_id="ercot_west_tx",
        name="West Texas AI Campus (ERCOT)",
        region="USA · Semi-Arid Wind + Hot Summer Peak",
        t_mean_c=19.2,
        t_seasonal_amp_c=12.5,
        t_diurnal_amp_c=7.2,
        rh_mean=0.44,
        tou_offpeak_usd=0.042,
        tou_mid_usd=0.088,
        tou_peak_usd=0.185,
        summer_peak_mult=1.35,
        grid_gco2_kwh=375.0,
        demand_charge_kw_mo=14.5,
    ),
    "pjm_ashburn_va": DataCenterHub(
        hub_id="pjm_ashburn_va",
        name="Northern Virginia — Ashburn (PJM)",
        region="USA · Humid Continental Data Center Alley",
        t_mean_c=14.0,
        t_seasonal_amp_c=12.8,
        t_diurnal_amp_c=5.2,
        rh_mean=0.66,
        tou_offpeak_usd=0.068,
        tou_mid_usd=0.098,
        tou_peak_usd=0.148,
        summer_peak_mult=1.18,
        grid_gco2_kwh=340.0,
        demand_charge_kw_mo=16.0,
    ),
    "eu_frankfurt_de": DataCenterHub(
        hub_id="eu_frankfurt_de",
        name="Frankfurt / Milan Core Hub (EU-PUN)",
        region="Europe · Cool Temperate, High Industrial Tariff",
        t_mean_c=11.4,
        t_seasonal_amp_c=10.6,
        t_diurnal_amp_c=4.8,
        rh_mean=0.70,
        tou_offpeak_usd=0.142,
        tou_mid_usd=0.198,
        tou_peak_usd=0.285,
        summer_peak_mult=1.10,
        grid_gco2_kwh=295.0,
        demand_charge_kw_mo=18.5,
    ),
    "apac_singapore": DataCenterHub(
        hub_id="apac_singapore",
        name="Singapore Tropical Tier-4 Hub (APAC)",
        region="Southeast Asia · Year-Round Tropical Heat & Humidity",
        t_mean_c=29.2,
        t_seasonal_amp_c=1.6,
        t_diurnal_amp_c=3.2,
        rh_mean=0.81,
        tou_offpeak_usd=0.182,
        tou_mid_usd=0.220,
        tou_peak_usd=0.268,
        summer_peak_mult=1.06,
        grid_gco2_kwh=408.0,
        demand_charge_kw_mo=19.0,
    ),
}


def get_hub(hub_id: str) -> DataCenterHub:
    if hub_id not in DATA_CENTER_HUBS:
        valid = ", ".join(sorted(DATA_CENTER_HUBS.keys()))
        raise KeyError(f"Unknown hub_id '{hub_id}'. Valid hubs: {valid}")
    return DATA_CENTER_HUBS[hub_id]


def list_hubs() -> List[Dict[str, object]]:
    return [h.to_dict() for h in DATA_CENTER_HUBS.values()]


def _stull_wet_bulb(t_c: float, rh_pct: float) -> float:
    """Stull (2011) empirical wet-bulb temperature formula (accurate within +/-0.3 C)."""
    rh = max(5.0, min(99.0, rh_pct))
    tw = (
        t_c * math.atan(0.151977 * math.sqrt(rh + 8.313659))
        + math.atan(t_c + rh)
        - math.atan(rh - 1.676331)
        + 0.00391838 * (rh ** 1.5) * math.atan(0.023101 * rh)
        - 4.686035
    )
    return min(t_c, tw)


def generate_year_profile(hub_id: str, *, seed: int = 2026, n_hours: int = 8760) -> List[HourlyEnvironment]:
    """Generate deterministic full-year (8,760-hour) weather + wet-bulb + TOU tariff time series."""
    hub = get_hub(hub_id)
    rng = random.Random(seed + sum(ord(c) for c in hub_id) * 31)
    rows: List[HourlyEnvironment] = []
    synoptic = 0.0  # AR(1) multi-day heatwave / cold-snap persistence (tau ~ 48 hours)

    for h in range(n_hours):
        day = h // 24
        hod = h % 24
        # Peak summer around day 200 (mid-July in Northern Hemisphere)
        season_phase = -math.cos(2.0 * math.pi * (day - 18) / 365.0)
        # Peak daily temperature at 15:00 local time
        diurnal_phase = -math.cos(2.0 * math.pi * (hod - 3) / 24.0)

        # Synoptic AR(1) weather anomaly (heatwaves up to +5.5 C, cold snaps down to -5.5 C)
        synoptic = 0.975 * synoptic + rng.gauss(0.0, 0.55)
        synoptic = max(-6.5, min(6.5, synoptic))

        t_amb = hub.t_mean_c + hub.t_seasonal_amp_c * season_phase + hub.t_diurnal_amp_c * diurnal_phase + synoptic
        # Humidity dips slightly in hot afternoons and rises at night
        rh_pct = max(18.0, min(96.0, 100.0 * (hub.rh_mean - 0.11 * diurnal_phase - 0.04 * season_phase)))
        t_wb = _stull_wet_bulb(t_amb, rh_pct)

        # Time-of-Use tariff + summer scarcity multiplier on hot afternoons
        is_summer = 150 <= day <= 265
        if 13 <= hod <= 19:
            price = hub.tou_peak_usd * (hub.summer_peak_mult if is_summer else 1.0)
            is_peak = True
        elif 7 <= hod <= 12 or 20 <= hod <= 21:
            price = hub.tou_mid_usd
            is_peak = False
        else:
            price = hub.tou_offpeak_usd
            is_peak = False

        # Slight diurnal carbon intensity shift (cleaner midday solar / nighttime wind)
        gco2 = hub.grid_gco2_kwh * (1.0 + 0.08 * (1.0 if is_peak else -0.5))

        rows.append(
            HourlyEnvironment(
                hour_of_year=h,
                day_of_year=day,
                hour_of_day=hod,
                t_amb_c=round(t_amb, 2),
                t_wb_c=round(t_wb, 2),
                elec_price_kwh=round(price, 5),
                grid_gco2_kwh=round(gco2, 1),
                is_peak_tou=is_peak,
            )
        )
    return rows
