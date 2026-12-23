"""What each ship type is built with."""


def _spec(role: str, frame: str, speed: int, fuel: int, cargo: int, mounts=(), modules=(), engine="ION_DRIVE_I",
          reactor="FISSION_I") -> dict:
    return dict(role=role, frame=f"FRAME_{frame}", speed=speed, fuel_capacity=fuel, cargo_capacity=cargo,
                mounts=tuple(f"MOUNT_{m}" for m in mounts), modules=tuple(f"MODULE_{m}" for m in modules),
                engine=f"ENGINE_{engine}", reactor=f"REACTOR_{reactor}")


_HOLD = ("CARGO_HOLD_II",)
SPECS = {
    "SHIP_COMMAND": _spec("COMMAND", "FRIGATE", 36, 400, 40, ("SURVEYOR_II", "MINING_LASER_II", "GAS_SIPHON_II"),
                          ("CARGO_HOLD_II", "MINERAL_PROCESSOR_I", "GAS_PROCESSOR_I")),
    "SHIP_PROBE": _spec("SATELLITE", "PROBE", 9, 0, 0, engine="IMPULSE_DRIVE_I", reactor="SOLAR_I"),
    "SHIP_LIGHT_SHUTTLE": _spec("TRANSPORT", "SHUTTLE", 15, 400, 40, modules=_HOLD),
    "SHIP_LIGHT_HAULER": _spec("HAULER", "LIGHT_FREIGHTER", 15, 600, 80, modules=_HOLD),
    "SHIP_HEAVY_FREIGHTER": _spec("HAULER", "HEAVY_FREIGHTER", 12, 900, 180, modules=_HOLD),
    "SHIP_EXPLORER": _spec("EXPLORER", "EXPLORER", 30, 800, 0),
    "SHIP_MINING_DRONE": _spec("EXCAVATOR", "DRONE", 9, 80, 15, ("MINING_LASER_I",),
                               ("CARGO_HOLD_I", "MINERAL_PROCESSOR_I"), "IMPULSE_DRIVE_I", "CHEMICAL_I"),
    "SHIP_SIPHON_DRONE": _spec("EXCAVATOR", "DRONE", 9, 80, 15, ("GAS_SIPHON_I",),
                               ("CARGO_HOLD_I", "GAS_PROCESSOR_I"), "IMPULSE_DRIVE_I", "CHEMICAL_I"),
    "SHIP_SURVEYOR": _spec("SURVEYOR", "DRONE", 9, 80, 0, ("SURVEYOR_I",), (), "IMPULSE_DRIVE_I", "CHEMICAL_I"),
}
