"""Live DMTF Redfish CDU Control Loop, Modbus Register Dispatch & Hash-Chained Audit Ledger Example."""

from periastra_coolops import SafetySupervisor


def main() -> None:
    supervisor = SafetySupervisor()

    frames = [
        # Frame 1: Normal hot afternoon -> triggers thermal slew-rate clamp from 22.0 C -> 24.0 C
        {
            "Id": "CDU-01",
            "SecondaryCoolantConnector": {"SupplyTemperatureCelsius": {"Reading": 22.0}, "DeltaPressurekPa": {"Reading": 170.0}},
            "EnvironmentMetrics": {"TemperatureCelsius": {"Reading": 35.0}, "HumidityPercent": {"Reading": 52.0}},
            "Oem": {"Periastra": {"RackPlatform": "gb200_nvl72", "Coolant": "pg25", "EstimatedFouling": 0.15, "TariffUsdPerKwh": 0.21, "SensorAgeSeconds": 4.0}},
        },
        # Frame 2: Next hour smooth ramp -> continues gliding toward certified interior optimum
        {
            "Id": "CDU-01",
            "SecondaryCoolantConnector": {"SupplyTemperatureCelsius": {"Reading": 24.0}, "DeltaPressurekPa": {"Reading": 168.0}},
            "EnvironmentMetrics": {"TemperatureCelsius": {"Reading": 36.0}, "HumidityPercent": {"Reading": 50.0}},
            "Oem": {"Periastra": {"RackPlatform": "gb200_nvl72", "Coolant": "pg25", "EstimatedFouling": 0.15, "TariffUsdPerKwh": 0.23, "SensorAgeSeconds": 3.0}},
        },
        # Frame 3: Stale BMS telemetry (>120s) -> fail-closed safety interlock reverts to safe baseline
        {
            "Id": "CDU-01",
            "SecondaryCoolantConnector": {"SupplyTemperatureCelsius": {"Reading": 26.0}},
            "EnvironmentMetrics": {"TemperatureCelsius": {"Reading": 36.0}, "HumidityPercent": {"Reading": 50.0}},
            "Oem": {"Periastra": {"RackPlatform": "gb200_nvl72", "Coolant": "pg25", "SensorAgeSeconds": 240.0}},
        },
    ]

    for idx, frame in enumerate(frames, 1):
        out = supervisor.step_from_redfish(frame)
        print(f"Step {idx} | Mode={out['mode']} | T_sup*={out['t_sup_cmd_c']} C | Interlocks={out['interlocks_triggered']}")
        print(f"       | Modbus 40001-40003={out['commands']['modbus_holding_registers']}")
        print(f"       | Chained SHA-256={out['certificate']['sha256'][:20]}...")

    chain_ok, bad_idx, msg = supervisor.ledger.verify_chain()
    print(f"\nHash-Chained Audit Ledger Verification: {chain_ok} ({msg})")


if __name__ == "__main__":
    main()
