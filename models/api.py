"""Generated from spec/openapi.json by scripts/generate_models.py. Do not edit."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import AnyUrl, BaseModel, Field


class FactionSymbol(StrEnum):
    """
    The symbol of the faction.
    """

    COSMIC = "COSMIC"
    VOID = "VOID"
    GALACTIC = "GALACTIC"
    QUANTUM = "QUANTUM"
    DOMINION = "DOMINION"
    ASTRO = "ASTRO"
    CORSAIRS = "CORSAIRS"
    OBSIDIAN = "OBSIDIAN"
    AEGIS = "AEGIS"
    UNITED = "UNITED"
    SOLITARY = "SOLITARY"
    COBALT = "COBALT"
    OMEGA = "OMEGA"
    ECHO = "ECHO"
    LORDS = "LORDS"
    CULT = "CULT"
    ANCIENTS = "ANCIENTS"
    SHADOW = "SHADOW"
    ETHEREAL = "ETHEREAL"


class FactionTraitSymbol(StrEnum):
    """
    The unique identifier of the trait.
    """

    BUREAUCRATIC = "BUREAUCRATIC"
    SECRETIVE = "SECRETIVE"
    CAPITALISTIC = "CAPITALISTIC"
    INDUSTRIOUS = "INDUSTRIOUS"
    PEACEFUL = "PEACEFUL"
    DISTRUSTFUL = "DISTRUSTFUL"
    WELCOMING = "WELCOMING"
    SMUGGLERS = "SMUGGLERS"
    SCAVENGERS = "SCAVENGERS"
    REBELLIOUS = "REBELLIOUS"
    EXILES = "EXILES"
    PIRATES = "PIRATES"
    RAIDERS = "RAIDERS"
    CLAN = "CLAN"
    GUILD = "GUILD"
    DOMINION = "DOMINION"
    FRINGE = "FRINGE"
    FORSAKEN = "FORSAKEN"
    ISOLATED = "ISOLATED"
    LOCALIZED = "LOCALIZED"
    ESTABLISHED = "ESTABLISHED"
    NOTABLE = "NOTABLE"
    DOMINANT = "DOMINANT"
    INESCAPABLE = "INESCAPABLE"
    INNOVATIVE = "INNOVATIVE"
    BOLD = "BOLD"
    VISIONARY = "VISIONARY"
    CURIOUS = "CURIOUS"
    DARING = "DARING"
    EXPLORATORY = "EXPLORATORY"
    RESOURCEFUL = "RESOURCEFUL"
    FLEXIBLE = "FLEXIBLE"
    COOPERATIVE = "COOPERATIVE"
    UNITED = "UNITED"
    STRATEGIC = "STRATEGIC"
    INTELLIGENT = "INTELLIGENT"
    RESEARCH_FOCUSED = "RESEARCH_FOCUSED"
    COLLABORATIVE = "COLLABORATIVE"
    PROGRESSIVE = "PROGRESSIVE"
    MILITARISTIC = "MILITARISTIC"
    TECHNOLOGICALLY_ADVANCED = "TECHNOLOGICALLY_ADVANCED"
    AGGRESSIVE = "AGGRESSIVE"
    IMPERIALISTIC = "IMPERIALISTIC"
    TREASURE_HUNTERS = "TREASURE_HUNTERS"
    DEXTEROUS = "DEXTEROUS"
    UNPREDICTABLE = "UNPREDICTABLE"
    BRUTAL = "BRUTAL"
    FLEETING = "FLEETING"
    ADAPTABLE = "ADAPTABLE"
    SELF_SUFFICIENT = "SELF_SUFFICIENT"
    DEFENSIVE = "DEFENSIVE"
    PROUD = "PROUD"
    DIVERSE = "DIVERSE"
    INDEPENDENT = "INDEPENDENT"
    SELF_INTERESTED = "SELF_INTERESTED"
    FRAGMENTED = "FRAGMENTED"
    COMMERCIAL = "COMMERCIAL"
    FREE_MARKETS = "FREE_MARKETS"
    ENTREPRENEURIAL = "ENTREPRENEURIAL"


class Meta(BaseModel):
    """
    Meta details for pagination.
    """

    total: int = Field(..., ge=0)
    """
    Shows the total amount of items of this kind that exist.
    """
    page: int = Field(..., ge=1)
    """
    A page denotes an amount of items, offset from the first item. Each page holds an amount of items equal to the `limit`.
    """
    limit: int = Field(..., ge=1, le=20)
    """
    The amount of items in each page. Limits how many items can be fetched at once.
    """


class PublicAgent(BaseModel):
    """
    Public agent details.
    """

    symbol: str = Field(..., max_length=14, min_length=3)
    """
    Symbol of the agent.
    """
    headquarters: str = Field(..., min_length=1)
    """
    The headquarters of the agent.
    """
    credits: int
    """
    The number of credits the agent has available. Credits can be negative if funds have been overdrawn.
    """
    startingFaction: str = Field(..., min_length=1)
    """
    The faction the agent started with.
    """
    shipCount: int
    """
    How many ships are owned by the agent.
    """


class SystemType(StrEnum):
    """
    The type of system.
    """

    NEUTRON_STAR = "NEUTRON_STAR"
    RED_STAR = "RED_STAR"
    ORANGE_STAR = "ORANGE_STAR"
    BLUE_STAR = "BLUE_STAR"
    YOUNG_STAR = "YOUNG_STAR"
    WHITE_DWARF = "WHITE_DWARF"
    BLACK_HOLE = "BLACK_HOLE"
    HYPERGIANT = "HYPERGIANT"
    NEBULA = "NEBULA"
    UNSTABLE = "UNSTABLE"


class WaypointType(StrEnum):
    """
    The type of waypoint.
    """

    PLANET = "PLANET"
    GAS_GIANT = "GAS_GIANT"
    MOON = "MOON"
    ORBITAL_STATION = "ORBITAL_STATION"
    JUMP_GATE = "JUMP_GATE"
    ASTEROID_FIELD = "ASTEROID_FIELD"
    ASTEROID = "ASTEROID"
    ENGINEERED_ASTEROID = "ENGINEERED_ASTEROID"
    ASTEROID_BASE = "ASTEROID_BASE"
    NEBULA = "NEBULA"
    DEBRIS_FIELD = "DEBRIS_FIELD"
    GRAVITY_WELL = "GRAVITY_WELL"
    ARTIFICIAL_GRAVITY_WELL = "ARTIFICIAL_GRAVITY_WELL"
    FUEL_STATION = "FUEL_STATION"


class WaypointOrbital(BaseModel):
    """
    An orbital is another waypoint that orbits a parent waypoint.
    """

    symbol: str = Field(..., min_length=1)
    """
    The symbol of the orbiting waypoint.
    """


class SystemFaction(BaseModel):
    symbol: FactionSymbol


class WaypointFaction(BaseModel):
    """
    The faction that controls the waypoint.
    """

    symbol: FactionSymbol


class WaypointTraitSymbol(StrEnum):
    """
    The unique identifier of the trait.
    """

    UNCHARTED = "UNCHARTED"
    UNDER_CONSTRUCTION = "UNDER_CONSTRUCTION"
    MARKETPLACE = "MARKETPLACE"
    SHIPYARD = "SHIPYARD"
    OUTPOST = "OUTPOST"
    SCATTERED_SETTLEMENTS = "SCATTERED_SETTLEMENTS"
    SPRAWLING_CITIES = "SPRAWLING_CITIES"
    MEGA_STRUCTURES = "MEGA_STRUCTURES"
    PIRATE_BASE = "PIRATE_BASE"
    OVERCROWDED = "OVERCROWDED"
    HIGH_TECH = "HIGH_TECH"
    CORRUPT = "CORRUPT"
    BUREAUCRATIC = "BUREAUCRATIC"
    TRADING_HUB = "TRADING_HUB"
    INDUSTRIAL = "INDUSTRIAL"
    BLACK_MARKET = "BLACK_MARKET"
    RESEARCH_FACILITY = "RESEARCH_FACILITY"
    MILITARY_BASE = "MILITARY_BASE"
    SURVEILLANCE_OUTPOST = "SURVEILLANCE_OUTPOST"
    EXPLORATION_OUTPOST = "EXPLORATION_OUTPOST"
    MINERAL_DEPOSITS = "MINERAL_DEPOSITS"
    COMMON_METAL_DEPOSITS = "COMMON_METAL_DEPOSITS"
    PRECIOUS_METAL_DEPOSITS = "PRECIOUS_METAL_DEPOSITS"
    RARE_METAL_DEPOSITS = "RARE_METAL_DEPOSITS"
    METHANE_POOLS = "METHANE_POOLS"
    ICE_CRYSTALS = "ICE_CRYSTALS"
    EXPLOSIVE_GASES = "EXPLOSIVE_GASES"
    STRONG_MAGNETOSPHERE = "STRONG_MAGNETOSPHERE"
    VIBRANT_AURORAS = "VIBRANT_AURORAS"
    SALT_FLATS = "SALT_FLATS"
    CANYONS = "CANYONS"
    PERPETUAL_DAYLIGHT = "PERPETUAL_DAYLIGHT"
    PERPETUAL_OVERCAST = "PERPETUAL_OVERCAST"
    DRY_SEABEDS = "DRY_SEABEDS"
    MAGMA_SEAS = "MAGMA_SEAS"
    SUPERVOLCANOES = "SUPERVOLCANOES"
    ASH_CLOUDS = "ASH_CLOUDS"
    VAST_RUINS = "VAST_RUINS"
    MUTATED_FLORA = "MUTATED_FLORA"
    TERRAFORMED = "TERRAFORMED"
    EXTREME_TEMPERATURES = "EXTREME_TEMPERATURES"
    EXTREME_PRESSURE = "EXTREME_PRESSURE"
    DIVERSE_LIFE = "DIVERSE_LIFE"
    SCARCE_LIFE = "SCARCE_LIFE"
    FOSSILS = "FOSSILS"
    WEAK_GRAVITY = "WEAK_GRAVITY"
    STRONG_GRAVITY = "STRONG_GRAVITY"
    CRUSHING_GRAVITY = "CRUSHING_GRAVITY"
    TOXIC_ATMOSPHERE = "TOXIC_ATMOSPHERE"
    CORROSIVE_ATMOSPHERE = "CORROSIVE_ATMOSPHERE"
    BREATHABLE_ATMOSPHERE = "BREATHABLE_ATMOSPHERE"
    THIN_ATMOSPHERE = "THIN_ATMOSPHERE"
    JOVIAN = "JOVIAN"
    ROCKY = "ROCKY"
    VOLCANIC = "VOLCANIC"
    FROZEN = "FROZEN"
    SWAMP = "SWAMP"
    BARREN = "BARREN"
    TEMPERATE = "TEMPERATE"
    JUNGLE = "JUNGLE"
    OCEAN = "OCEAN"
    RADIOACTIVE = "RADIOACTIVE"
    MICRO_GRAVITY_ANOMALIES = "MICRO_GRAVITY_ANOMALIES"
    DEBRIS_CLUSTER = "DEBRIS_CLUSTER"
    DEEP_CRATERS = "DEEP_CRATERS"
    SHALLOW_CRATERS = "SHALLOW_CRATERS"
    UNSTABLE_COMPOSITION = "UNSTABLE_COMPOSITION"
    HOLLOWED_INTERIOR = "HOLLOWED_INTERIOR"
    STRIPPED = "STRIPPED"


class WaypointModifierSymbol(StrEnum):
    """
    The unique identifier of the modifier.
    """

    STRIPPED = "STRIPPED"
    UNSTABLE = "UNSTABLE"
    RADIATION_LEAK = "RADIATION_LEAK"
    CRITICAL_LIMIT = "CRITICAL_LIMIT"
    CIVIL_UNREST = "CIVIL_UNREST"


class Chart(BaseModel):
    """
    The chart of a system or waypoint, which makes the location visible to other agents.
    """

    waypointSymbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint.
    """
    submittedBy: str
    """
    The agent that submitted the chart for this waypoint.
    """
    submittedOn: datetime
    """
    The time the chart for this waypoint was submitted.
    """


class TradeSymbol(StrEnum):
    """
    The good's symbol.
    """

    PRECIOUS_STONES = "PRECIOUS_STONES"
    QUARTZ_SAND = "QUARTZ_SAND"
    SILICON_CRYSTALS = "SILICON_CRYSTALS"
    AMMONIA_ICE = "AMMONIA_ICE"
    LIQUID_HYDROGEN = "LIQUID_HYDROGEN"
    LIQUID_NITROGEN = "LIQUID_NITROGEN"
    ICE_WATER = "ICE_WATER"
    EXOTIC_MATTER = "EXOTIC_MATTER"
    ADVANCED_CIRCUITRY = "ADVANCED_CIRCUITRY"
    GRAVITON_EMITTERS = "GRAVITON_EMITTERS"
    IRON = "IRON"
    IRON_ORE = "IRON_ORE"
    COPPER = "COPPER"
    COPPER_ORE = "COPPER_ORE"
    ALUMINUM = "ALUMINUM"
    ALUMINUM_ORE = "ALUMINUM_ORE"
    SILVER = "SILVER"
    SILVER_ORE = "SILVER_ORE"
    GOLD = "GOLD"
    GOLD_ORE = "GOLD_ORE"
    PLATINUM = "PLATINUM"
    PLATINUM_ORE = "PLATINUM_ORE"
    DIAMONDS = "DIAMONDS"
    URANITE = "URANITE"
    URANITE_ORE = "URANITE_ORE"
    MERITIUM = "MERITIUM"
    MERITIUM_ORE = "MERITIUM_ORE"
    HYDROCARBON = "HYDROCARBON"
    ANTIMATTER = "ANTIMATTER"
    FAB_MATS = "FAB_MATS"
    FERTILIZERS = "FERTILIZERS"
    FABRICS = "FABRICS"
    FOOD = "FOOD"
    JEWELRY = "JEWELRY"
    MACHINERY = "MACHINERY"
    FIREARMS = "FIREARMS"
    ASSAULT_RIFLES = "ASSAULT_RIFLES"
    MILITARY_EQUIPMENT = "MILITARY_EQUIPMENT"
    EXPLOSIVES = "EXPLOSIVES"
    LAB_INSTRUMENTS = "LAB_INSTRUMENTS"
    AMMUNITION = "AMMUNITION"
    ELECTRONICS = "ELECTRONICS"
    SHIP_PLATING = "SHIP_PLATING"
    SHIP_PARTS = "SHIP_PARTS"
    EQUIPMENT = "EQUIPMENT"
    FUEL = "FUEL"
    MEDICINE = "MEDICINE"
    DRUGS = "DRUGS"
    CLOTHING = "CLOTHING"
    MICROPROCESSORS = "MICROPROCESSORS"
    PLASTICS = "PLASTICS"
    POLYNUCLEOTIDES = "POLYNUCLEOTIDES"
    BIOCOMPOSITES = "BIOCOMPOSITES"
    QUANTUM_STABILIZERS = "QUANTUM_STABILIZERS"
    NANOBOTS = "NANOBOTS"
    AI_MAINFRAMES = "AI_MAINFRAMES"
    QUANTUM_DRIVES = "QUANTUM_DRIVES"
    ROBOTIC_DRONES = "ROBOTIC_DRONES"
    CYBER_IMPLANTS = "CYBER_IMPLANTS"
    GENE_THERAPEUTICS = "GENE_THERAPEUTICS"
    NEURAL_CHIPS = "NEURAL_CHIPS"
    MOOD_REGULATORS = "MOOD_REGULATORS"
    VIRAL_AGENTS = "VIRAL_AGENTS"
    MICRO_FUSION_GENERATORS = "MICRO_FUSION_GENERATORS"
    SUPERGRAINS = "SUPERGRAINS"
    LASER_RIFLES = "LASER_RIFLES"
    HOLOGRAPHICS = "HOLOGRAPHICS"
    SHIP_SALVAGE = "SHIP_SALVAGE"
    RELIC_TECH = "RELIC_TECH"
    NOVEL_LIFEFORMS = "NOVEL_LIFEFORMS"
    BOTANICAL_SPECIMENS = "BOTANICAL_SPECIMENS"
    CULTURAL_ARTIFACTS = "CULTURAL_ARTIFACTS"
    FRAME_PROBE = "FRAME_PROBE"
    FRAME_DRONE = "FRAME_DRONE"
    FRAME_INTERCEPTOR = "FRAME_INTERCEPTOR"
    FRAME_RACER = "FRAME_RACER"
    FRAME_FIGHTER = "FRAME_FIGHTER"
    FRAME_FRIGATE = "FRAME_FRIGATE"
    FRAME_SHUTTLE = "FRAME_SHUTTLE"
    FRAME_EXPLORER = "FRAME_EXPLORER"
    FRAME_MINER = "FRAME_MINER"
    FRAME_LIGHT_FREIGHTER = "FRAME_LIGHT_FREIGHTER"
    FRAME_HEAVY_FREIGHTER = "FRAME_HEAVY_FREIGHTER"
    FRAME_TRANSPORT = "FRAME_TRANSPORT"
    FRAME_DESTROYER = "FRAME_DESTROYER"
    FRAME_CRUISER = "FRAME_CRUISER"
    FRAME_CARRIER = "FRAME_CARRIER"
    FRAME_BULK_FREIGHTER = "FRAME_BULK_FREIGHTER"
    REACTOR_SOLAR_I = "REACTOR_SOLAR_I"
    REACTOR_FUSION_I = "REACTOR_FUSION_I"
    REACTOR_FISSION_I = "REACTOR_FISSION_I"
    REACTOR_CHEMICAL_I = "REACTOR_CHEMICAL_I"
    REACTOR_ANTIMATTER_I = "REACTOR_ANTIMATTER_I"
    ENGINE_IMPULSE_DRIVE_I = "ENGINE_IMPULSE_DRIVE_I"
    ENGINE_ION_DRIVE_I = "ENGINE_ION_DRIVE_I"
    ENGINE_ION_DRIVE_II = "ENGINE_ION_DRIVE_II"
    ENGINE_HYPER_DRIVE_I = "ENGINE_HYPER_DRIVE_I"
    MODULE_MINERAL_PROCESSOR_I = "MODULE_MINERAL_PROCESSOR_I"
    MODULE_GAS_PROCESSOR_I = "MODULE_GAS_PROCESSOR_I"
    MODULE_CARGO_HOLD_I = "MODULE_CARGO_HOLD_I"
    MODULE_CARGO_HOLD_II = "MODULE_CARGO_HOLD_II"
    MODULE_CARGO_HOLD_III = "MODULE_CARGO_HOLD_III"
    MODULE_CREW_QUARTERS_I = "MODULE_CREW_QUARTERS_I"
    MODULE_ENVOY_QUARTERS_I = "MODULE_ENVOY_QUARTERS_I"
    MODULE_PASSENGER_CABIN_I = "MODULE_PASSENGER_CABIN_I"
    MODULE_MICRO_REFINERY_I = "MODULE_MICRO_REFINERY_I"
    MODULE_SCIENCE_LAB_I = "MODULE_SCIENCE_LAB_I"
    MODULE_JUMP_DRIVE_I = "MODULE_JUMP_DRIVE_I"
    MODULE_JUMP_DRIVE_II = "MODULE_JUMP_DRIVE_II"
    MODULE_JUMP_DRIVE_III = "MODULE_JUMP_DRIVE_III"
    MODULE_WARP_DRIVE_I = "MODULE_WARP_DRIVE_I"
    MODULE_WARP_DRIVE_II = "MODULE_WARP_DRIVE_II"
    MODULE_WARP_DRIVE_III = "MODULE_WARP_DRIVE_III"
    MODULE_SHIELD_GENERATOR_I = "MODULE_SHIELD_GENERATOR_I"
    MODULE_SHIELD_GENERATOR_II = "MODULE_SHIELD_GENERATOR_II"
    MODULE_ORE_REFINERY_I = "MODULE_ORE_REFINERY_I"
    MODULE_FUEL_REFINERY_I = "MODULE_FUEL_REFINERY_I"
    MOUNT_GAS_SIPHON_I = "MOUNT_GAS_SIPHON_I"
    MOUNT_GAS_SIPHON_II = "MOUNT_GAS_SIPHON_II"
    MOUNT_GAS_SIPHON_III = "MOUNT_GAS_SIPHON_III"
    MOUNT_SURVEYOR_I = "MOUNT_SURVEYOR_I"
    MOUNT_SURVEYOR_II = "MOUNT_SURVEYOR_II"
    MOUNT_SURVEYOR_III = "MOUNT_SURVEYOR_III"
    MOUNT_SENSOR_ARRAY_I = "MOUNT_SENSOR_ARRAY_I"
    MOUNT_SENSOR_ARRAY_II = "MOUNT_SENSOR_ARRAY_II"
    MOUNT_SENSOR_ARRAY_III = "MOUNT_SENSOR_ARRAY_III"
    MOUNT_MINING_LASER_I = "MOUNT_MINING_LASER_I"
    MOUNT_MINING_LASER_II = "MOUNT_MINING_LASER_II"
    MOUNT_MINING_LASER_III = "MOUNT_MINING_LASER_III"
    MOUNT_LASER_CANNON_I = "MOUNT_LASER_CANNON_I"
    MOUNT_MISSILE_LAUNCHER_I = "MOUNT_MISSILE_LAUNCHER_I"
    MOUNT_TURRET_I = "MOUNT_TURRET_I"
    SHIP_PROBE = "SHIP_PROBE"
    SHIP_MINING_DRONE = "SHIP_MINING_DRONE"
    SHIP_SIPHON_DRONE = "SHIP_SIPHON_DRONE"
    SHIP_INTERCEPTOR = "SHIP_INTERCEPTOR"
    SHIP_LIGHT_HAULER = "SHIP_LIGHT_HAULER"
    SHIP_COMMAND_FRIGATE = "SHIP_COMMAND_FRIGATE"
    SHIP_EXPLORER = "SHIP_EXPLORER"
    SHIP_HEAVY_FREIGHTER = "SHIP_HEAVY_FREIGHTER"
    SHIP_LIGHT_SHUTTLE = "SHIP_LIGHT_SHUTTLE"
    SHIP_ORE_HOUND = "SHIP_ORE_HOUND"
    SHIP_REFINING_FREIGHTER = "SHIP_REFINING_FREIGHTER"
    SHIP_SURVEYOR = "SHIP_SURVEYOR"
    SHIP_BULK_FREIGHTER = "SHIP_BULK_FREIGHTER"


class ShipCargoItem(BaseModel):
    """
    The type of cargo item and the number of units.
    """

    symbol: TradeSymbol
    name: str
    """
    The name of the cargo item type.
    """
    description: str
    """
    The description of the cargo item type.
    """
    units: int = Field(..., ge=1)
    """
    The number of units of the cargo item.
    """


class TradeGood(BaseModel):
    """
    A good that can be traded for other goods or currency.
    """

    symbol: TradeSymbol
    name: str
    """
    The name of the good.
    """
    description: str
    """
    The description of the good.
    """


class SupplyLevel(StrEnum):
    """
    The supply level of a trade good.
    """

    SCARCE = "SCARCE"
    LIMITED = "LIMITED"
    MODERATE = "MODERATE"
    HIGH = "HIGH"
    ABUNDANT = "ABUNDANT"


class ActivityLevel(StrEnum):
    """
    The activity level of a trade good. If the good is an import, this represents how strong consumption is. If the good is an export, this represents how strong the production is for the good. When activity is strong, consumption or production is near maximum capacity. When activity is weak, consumption or production is near minimum capacity.
    """

    WEAK = "WEAK"
    GROWING = "GROWING"
    STRONG = "STRONG"
    RESTRICTED = "RESTRICTED"


class JumpGate(BaseModel):
    """
    Details of a jump gate waypoint.
    """

    symbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint.
    """
    connections: list[str]
    """
    All the gates that are connected to this waypoint.
    """


class ShipType(StrEnum):
    """
    Type of ship
    """

    SHIP_PROBE = "SHIP_PROBE"
    SHIP_MINING_DRONE = "SHIP_MINING_DRONE"
    SHIP_SIPHON_DRONE = "SHIP_SIPHON_DRONE"
    SHIP_INTERCEPTOR = "SHIP_INTERCEPTOR"
    SHIP_LIGHT_HAULER = "SHIP_LIGHT_HAULER"
    SHIP_COMMAND_FRIGATE = "SHIP_COMMAND_FRIGATE"
    SHIP_EXPLORER = "SHIP_EXPLORER"
    SHIP_HEAVY_FREIGHTER = "SHIP_HEAVY_FREIGHTER"
    SHIP_LIGHT_SHUTTLE = "SHIP_LIGHT_SHUTTLE"
    SHIP_ORE_HOUND = "SHIP_ORE_HOUND"
    SHIP_REFINING_FREIGHTER = "SHIP_REFINING_FREIGHTER"
    SHIP_SURVEYOR = "SHIP_SURVEYOR"
    SHIP_BULK_FREIGHTER = "SHIP_BULK_FREIGHTER"


class ShipyardTransaction(BaseModel):
    """
    Results of a transaction with a shipyard.
    """

    waypointSymbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint.
    """
    shipSymbol: str = Field(..., deprecated=True)
    """
    The symbol of the ship type (e.g. SHIP_MINING_DRONE) that was the subject of the transaction. Contrary to what the name implies, this is NOT the symbol of the ship that was purchased.
    """
    shipType: str
    """
    The symbol of the ship type (e.g. SHIP_MINING_DRONE) that was the subject of the transaction.
    """
    price: int = Field(..., ge=0)
    """
    The price of the transaction.
    """
    agentSymbol: str
    """
    The symbol of the agent that made the transaction.
    """
    timestamp: datetime
    """
    The timestamp of the transaction.
    """


class ShipRequirements(BaseModel):
    """
    The requirements for installation on a ship
    """

    power: int | None = None
    """
    The amount of power required from the reactor.
    """
    crew: int | None = None
    """
    The number of crew required for operation.
    """
    slots: int | None = None
    """
    The number of module slots required for installation.
    """


class ContractPayment(BaseModel):
    """
    Payments for the contract.
    """

    onAccepted: int
    """
    The amount of credits received up front for accepting the contract.
    """
    onFulfilled: int
    """
    The amount of credits received when the contract is fulfilled.
    """


class ContractDeliverGood(BaseModel):
    """
    The details of a delivery contract. Includes the type of good, units needed, and the destination.
    """

    tradeSymbol: str = Field(..., min_length=1)
    """
    The symbol of the trade good to deliver.
    """
    destinationSymbol: str = Field(..., min_length=1)
    """
    The destination where goods need to be delivered.
    """
    unitsRequired: int
    """
    The number of units that need to be delivered on this contract.
    """
    unitsFulfilled: int
    """
    The number of units fulfilled on this contract.
    """


class Agent(BaseModel):
    """
    Agent details.
    """

    accountId: str = Field(..., min_length=1)
    """
    Account ID that is tied to this agent. Only included on your own agent.
    """
    symbol: str = Field(..., max_length=14, min_length=3)
    """
    Symbol of the agent.
    """
    headquarters: str = Field(..., min_length=1)
    """
    The headquarters of the agent.
    """
    credits: int
    """
    The number of credits the agent has available. Credits can be negative if funds have been overdrawn.
    """
    startingFaction: str = Field(..., min_length=1)
    """
    The faction the agent started with.
    """
    shipCount: int
    """
    How many ships are owned by the agent.
    """


class AgentEvent(BaseModel):
    """
    Agent event details.
    """

    id: str
    type: str
    message: str
    data: Any | None = None
    createdAt: datetime


class ShipRole(StrEnum):
    """
    The registered role of the ship
    """

    FABRICATOR = "FABRICATOR"
    HARVESTER = "HARVESTER"
    HAULER = "HAULER"
    INTERCEPTOR = "INTERCEPTOR"
    EXCAVATOR = "EXCAVATOR"
    TRANSPORT = "TRANSPORT"
    REPAIR = "REPAIR"
    SURVEYOR = "SURVEYOR"
    COMMAND = "COMMAND"
    CARRIER = "CARRIER"
    PATROL = "PATROL"
    SATELLITE = "SATELLITE"
    EXPLORER = "EXPLORER"
    REFINERY = "REFINERY"


class ShipNavRouteWaypoint(BaseModel):
    """
    The destination or departure of a ships nav route.
    """

    symbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint.
    """
    type: WaypointType
    systemSymbol: str = Field(..., min_length=1)
    """
    The symbol of the system.
    """
    x: int
    """
    Position in the universe in the x axis.
    """
    y: int
    """
    Position in the universe in the y axis.
    """


class ShipNavStatus(StrEnum):
    """
    The current status of the ship
    """

    IN_TRANSIT = "IN_TRANSIT"
    IN_ORBIT = "IN_ORBIT"
    DOCKED = "DOCKED"


class ShipNavFlightMode(StrEnum):
    """
    The ship's set speed when traveling between waypoints or systems.
    """

    DRIFT = "DRIFT"
    STEALTH = "STEALTH"
    CRUISE = "CRUISE"
    BURN = "BURN"


class Cooldown(BaseModel):
    """
    A cooldown is a period of time in which a ship cannot perform certain actions.
    """

    shipSymbol: str = Field(..., min_length=1)
    """
    The symbol of the ship that is on cooldown
    """
    totalSeconds: int = Field(..., ge=0)
    """
    The total duration of the cooldown in seconds
    """
    remainingSeconds: int = Field(..., ge=0)
    """
    The remaining duration of the cooldown in seconds
    """
    expiration: datetime | None = None
    """
    The date and time when the cooldown expires in ISO 8601 format
    """


class ChartTransaction(BaseModel):
    """
    Result of a chart transaction.
    """

    waypointSymbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint.
    """
    shipSymbol: str
    """
    The symbol of the ship.
    """
    totalPrice: int = Field(..., ge=0)
    """
    The total price of the transaction.
    """
    timestamp: datetime
    """
    The timestamp of the transaction.
    """


class ExtractionYield(BaseModel):
    """
    A yield from the extraction operation.
    """

    symbol: TradeSymbol
    units: int
    """
    The number of units extracted that were placed into the ship's cargo hold.
    """


class SurveyDeposit(BaseModel):
    """
    A surveyed deposit of a mineral or resource available for extraction.
    """

    symbol: TradeSymbol
    """
    The symbol of the deposit.
    """


class SurveySize(StrEnum):
    """
    The size of the deposit. This value indicates how much can be extracted from the survey before it is exhausted.
    """

    SMALL = "SMALL"
    MODERATE = "MODERATE"
    LARGE = "LARGE"


class ScannedSystem(BaseModel):
    """
    Details of a system was that scanned.
    """

    symbol: str = Field(..., min_length=1)
    """
    Symbol of the system.
    """
    sectorSymbol: str = Field(..., min_length=1)
    """
    Symbol of the system's sector.
    """
    type: SystemType
    x: int
    """
    Position in the universe in the x axis.
    """
    y: int
    """
    Position in the universe in the y axis.
    """
    distance: int
    """
    The system's distance from the scanning ship.
    """


class ScrapTransaction(BaseModel):
    """
    Result of a scrap transaction.
    """

    waypointSymbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint.
    """
    shipSymbol: str
    """
    The symbol of the ship.
    """
    totalPrice: int = Field(..., ge=0)
    """
    The total price of the transaction.
    """
    timestamp: datetime
    """
    The timestamp of the transaction.
    """


class RepairTransaction(BaseModel):
    """
    Result of a repair transaction.
    """

    waypointSymbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint.
    """
    shipSymbol: str
    """
    The symbol of the ship.
    """
    totalPrice: int = Field(..., ge=0)
    """
    The total price of the transaction.
    """
    timestamp: datetime
    """
    The timestamp of the transaction.
    """


class SiphonYield(BaseModel):
    """
    A yield from the siphon operation.
    """

    symbol: TradeSymbol
    units: int
    """
    The number of units siphoned that were placed into the ship's cargo hold.
    """


class ShipModificationTransaction(BaseModel):
    """
    Result of a transaction for a ship modification, such as installing a mount or a module.
    """

    waypointSymbol: str
    """
    The symbol of the waypoint where the transaction took place.
    """
    shipSymbol: str
    """
    The symbol of the ship that made the transaction.
    """
    tradeSymbol: str
    """
    The symbol of the trade good.
    """
    totalPrice: int = Field(..., ge=0)
    """
    The total price of the transaction.
    """
    timestamp: datetime
    """
    The timestamp of the transaction.
    """


class MarketTransactionType(StrEnum):
    """
    The type of transaction.
    """

    PURCHASE = "PURCHASE"
    SELL = "SELL"


class MarketTradeGoodType(StrEnum):
    """
    The type of trade good (export, import, or exchange).
    """

    EXPORT = "EXPORT"
    IMPORT = "IMPORT"
    EXCHANGE = "EXCHANGE"


class ShipyardShipType(BaseModel):
    type: ShipType


class ShipyardShipCrew(BaseModel):
    required: int
    """
    The minimum number of crew members required to maintain the ship.
    """
    capacity: int
    """
    The maximum number of crew members the ship can support.
    """


class ShipFrameSymbol(StrEnum):
    """
    Symbol of the frame.
    """

    FRAME_PROBE = "FRAME_PROBE"
    FRAME_DRONE = "FRAME_DRONE"
    FRAME_INTERCEPTOR = "FRAME_INTERCEPTOR"
    FRAME_RACER = "FRAME_RACER"
    FRAME_FIGHTER = "FRAME_FIGHTER"
    FRAME_FRIGATE = "FRAME_FRIGATE"
    FRAME_SHUTTLE = "FRAME_SHUTTLE"
    FRAME_EXPLORER = "FRAME_EXPLORER"
    FRAME_MINER = "FRAME_MINER"
    FRAME_LIGHT_FREIGHTER = "FRAME_LIGHT_FREIGHTER"
    FRAME_HEAVY_FREIGHTER = "FRAME_HEAVY_FREIGHTER"
    FRAME_TRANSPORT = "FRAME_TRANSPORT"
    FRAME_DESTROYER = "FRAME_DESTROYER"
    FRAME_CRUISER = "FRAME_CRUISER"
    FRAME_CARRIER = "FRAME_CARRIER"
    FRAME_BULK_FREIGHTER = "FRAME_BULK_FREIGHTER"


class ShipReactorSymbol(StrEnum):
    """
    Symbol of the reactor.
    """

    REACTOR_SOLAR_I = "REACTOR_SOLAR_I"
    REACTOR_FUSION_I = "REACTOR_FUSION_I"
    REACTOR_FISSION_I = "REACTOR_FISSION_I"
    REACTOR_CHEMICAL_I = "REACTOR_CHEMICAL_I"
    REACTOR_ANTIMATTER_I = "REACTOR_ANTIMATTER_I"


class ShipEngineSymbol(StrEnum):
    """
    The symbol of the engine.
    """

    ENGINE_IMPULSE_DRIVE_I = "ENGINE_IMPULSE_DRIVE_I"
    ENGINE_ION_DRIVE_I = "ENGINE_ION_DRIVE_I"
    ENGINE_ION_DRIVE_II = "ENGINE_ION_DRIVE_II"
    ENGINE_HYPER_DRIVE_I = "ENGINE_HYPER_DRIVE_I"


class ShipModuleSymbol(StrEnum):
    """
    The symbol of the module.
    """

    MODULE_MINERAL_PROCESSOR_I = "MODULE_MINERAL_PROCESSOR_I"
    MODULE_GAS_PROCESSOR_I = "MODULE_GAS_PROCESSOR_I"
    MODULE_CARGO_HOLD_I = "MODULE_CARGO_HOLD_I"
    MODULE_CARGO_HOLD_II = "MODULE_CARGO_HOLD_II"
    MODULE_CARGO_HOLD_III = "MODULE_CARGO_HOLD_III"
    MODULE_CREW_QUARTERS_I = "MODULE_CREW_QUARTERS_I"
    MODULE_ENVOY_QUARTERS_I = "MODULE_ENVOY_QUARTERS_I"
    MODULE_PASSENGER_CABIN_I = "MODULE_PASSENGER_CABIN_I"
    MODULE_MICRO_REFINERY_I = "MODULE_MICRO_REFINERY_I"
    MODULE_ORE_REFINERY_I = "MODULE_ORE_REFINERY_I"
    MODULE_FUEL_REFINERY_I = "MODULE_FUEL_REFINERY_I"
    MODULE_SCIENCE_LAB_I = "MODULE_SCIENCE_LAB_I"
    MODULE_JUMP_DRIVE_I = "MODULE_JUMP_DRIVE_I"
    MODULE_JUMP_DRIVE_II = "MODULE_JUMP_DRIVE_II"
    MODULE_JUMP_DRIVE_III = "MODULE_JUMP_DRIVE_III"
    MODULE_WARP_DRIVE_I = "MODULE_WARP_DRIVE_I"
    MODULE_WARP_DRIVE_II = "MODULE_WARP_DRIVE_II"
    MODULE_WARP_DRIVE_III = "MODULE_WARP_DRIVE_III"
    MODULE_SHIELD_GENERATOR_I = "MODULE_SHIELD_GENERATOR_I"
    MODULE_SHIELD_GENERATOR_II = "MODULE_SHIELD_GENERATOR_II"


class ShipMountSymbol(StrEnum):
    """
    Symbol of this mount.
    """

    MOUNT_GAS_SIPHON_I = "MOUNT_GAS_SIPHON_I"
    MOUNT_GAS_SIPHON_II = "MOUNT_GAS_SIPHON_II"
    MOUNT_GAS_SIPHON_III = "MOUNT_GAS_SIPHON_III"
    MOUNT_SURVEYOR_I = "MOUNT_SURVEYOR_I"
    MOUNT_SURVEYOR_II = "MOUNT_SURVEYOR_II"
    MOUNT_SURVEYOR_III = "MOUNT_SURVEYOR_III"
    MOUNT_SENSOR_ARRAY_I = "MOUNT_SENSOR_ARRAY_I"
    MOUNT_SENSOR_ARRAY_II = "MOUNT_SENSOR_ARRAY_II"
    MOUNT_SENSOR_ARRAY_III = "MOUNT_SENSOR_ARRAY_III"
    MOUNT_MINING_LASER_I = "MOUNT_MINING_LASER_I"
    MOUNT_MINING_LASER_II = "MOUNT_MINING_LASER_II"
    MOUNT_MINING_LASER_III = "MOUNT_MINING_LASER_III"
    MOUNT_LASER_CANNON_I = "MOUNT_LASER_CANNON_I"
    MOUNT_MISSILE_LAUNCHER_I = "MOUNT_MISSILE_LAUNCHER_I"
    MOUNT_TURRET_I = "MOUNT_TURRET_I"


class ShipMountDeposit(StrEnum):
    QUARTZ_SAND = "QUARTZ_SAND"
    SILICON_CRYSTALS = "SILICON_CRYSTALS"
    PRECIOUS_STONES = "PRECIOUS_STONES"
    ICE_WATER = "ICE_WATER"
    AMMONIA_ICE = "AMMONIA_ICE"
    IRON_ORE = "IRON_ORE"
    COPPER_ORE = "COPPER_ORE"
    SILVER_ORE = "SILVER_ORE"
    ALUMINUM_ORE = "ALUMINUM_ORE"
    GOLD_ORE = "GOLD_ORE"
    PLATINUM_ORE = "PLATINUM_ORE"
    DIAMONDS = "DIAMONDS"
    URANITE_ORE = "URANITE_ORE"
    MERITIUM_ORE = "MERITIUM_ORE"


class ContractType(StrEnum):
    """
    Type of contract.
    """

    PROCUREMENT = "PROCUREMENT"
    TRANSPORT = "TRANSPORT"
    SHUTTLE = "SHUTTLE"


class ShipCrewRotation(StrEnum):
    """
    The rotation of crew shifts. A stricter shift improves the ship's performance. A more relaxed shift improves the crew's morale.
    """

    STRICT = "STRICT"
    RELAXED = "RELAXED"


class ShipFuelConsumed(BaseModel):
    """
    An object that only shows up when an action has consumed fuel in the process. Shows the fuel consumption data.
    """

    amount: int = Field(..., ge=0)
    """
    The amount of fuel consumed by the most recent transit or action.
    """
    timestamp: datetime
    """
    The time at which the fuel was consumed.
    """


class ShipConditionEventSymbol(StrEnum):
    """
    The symbol of the event that occurred.
    """

    REACTOR_OVERLOAD = "REACTOR_OVERLOAD"
    ENERGY_SPIKE_FROM_MINERAL = "ENERGY_SPIKE_FROM_MINERAL"
    SOLAR_FLARE_INTERFERENCE = "SOLAR_FLARE_INTERFERENCE"
    COOLANT_LEAK = "COOLANT_LEAK"
    POWER_DISTRIBUTION_FLUCTUATION = "POWER_DISTRIBUTION_FLUCTUATION"
    MAGNETIC_FIELD_DISRUPTION = "MAGNETIC_FIELD_DISRUPTION"
    HULL_MICROMETEORITE_STRIKES = "HULL_MICROMETEORITE_STRIKES"
    STRUCTURAL_STRESS_FRACTURES = "STRUCTURAL_STRESS_FRACTURES"
    CORROSIVE_MINERAL_CONTAMINATION = "CORROSIVE_MINERAL_CONTAMINATION"
    THERMAL_EXPANSION_MISMATCH = "THERMAL_EXPANSION_MISMATCH"
    VIBRATION_DAMAGE_FROM_DRILLING = "VIBRATION_DAMAGE_FROM_DRILLING"
    ELECTROMAGNETIC_FIELD_INTERFERENCE = "ELECTROMAGNETIC_FIELD_INTERFERENCE"
    IMPACT_WITH_EXTRACTED_DEBRIS = "IMPACT_WITH_EXTRACTED_DEBRIS"
    FUEL_EFFICIENCY_DEGRADATION = "FUEL_EFFICIENCY_DEGRADATION"
    COOLANT_SYSTEM_AGEING = "COOLANT_SYSTEM_AGEING"
    DUST_MICROABRASIONS = "DUST_MICROABRASIONS"
    THRUSTER_NOZZLE_WEAR = "THRUSTER_NOZZLE_WEAR"
    EXHAUST_PORT_CLOGGING = "EXHAUST_PORT_CLOGGING"
    BEARING_LUBRICATION_FADE = "BEARING_LUBRICATION_FADE"
    SENSOR_CALIBRATION_DRIFT = "SENSOR_CALIBRATION_DRIFT"
    HULL_MICROMETEORITE_DAMAGE = "HULL_MICROMETEORITE_DAMAGE"
    SPACE_DEBRIS_COLLISION = "SPACE_DEBRIS_COLLISION"
    THERMAL_STRESS = "THERMAL_STRESS"
    VIBRATION_OVERLOAD = "VIBRATION_OVERLOAD"
    PRESSURE_DIFFERENTIAL_STRESS = "PRESSURE_DIFFERENTIAL_STRESS"
    ELECTROMAGNETIC_SURGE_EFFECTS = "ELECTROMAGNETIC_SURGE_EFFECTS"
    ATMOSPHERIC_ENTRY_HEAT = "ATMOSPHERIC_ENTRY_HEAT"


class ShipConditionEventComponent(StrEnum):
    FRAME = "FRAME"
    REACTOR = "REACTOR"
    ENGINE = "ENGINE"


class ScannedShipFrame(BaseModel):
    """
    The frame of the ship.
    """

    symbol: str
    """
    The symbol of the frame.
    """


class ScannedShipReactor(BaseModel):
    """
    The reactor of the ship.
    """

    symbol: str
    """
    The symbol of the reactor.
    """


class ScannedShipEngine(BaseModel):
    """
    The engine of the ship.
    """

    symbol: str
    """
    The symbol of the engine.
    """


class ScannedShipMount(BaseModel):
    symbol: str
    """
    The symbol of the mount.
    """


class GetSupplyChainResponse(BaseModel):
    exportToImportMap: dict[str, list[str]]


class GetStatusResponseStats(BaseModel):
    accounts: int | None = None
    """
    Total number of accounts registered on the game server.
    """
    agents: int
    """
    Number of registered agents in the game.
    """
    ships: int
    """
    Total number of ships in the game.
    """
    systems: int
    """
    Total number of systems in the game.
    """
    waypoints: int
    """
    Total number of waypoints in the game.
    """


class GetStatusResponseHealth(BaseModel):
    lastMarketUpdate: str | None = None
    """
    The date/time when the market was last updated.
    """


class GetStatusResponseLeaderboardsMostCredit(BaseModel):
    agentSymbol: str
    """
    Symbol of the agent.
    """
    credits: int
    """
    Amount of credits.
    """


class GetStatusResponseLeaderboardsMostSubmittedChart(BaseModel):
    agentSymbol: str
    """
    Symbol of the agent.
    """
    chartCount: int
    """
    Amount of charts done by the agent.
    """


class GetStatusResponseServerResets(BaseModel):
    next: str
    """
    The date and time when the game server will reset.
    """
    frequency: str
    """
    How often we intend to reset the game server.
    """


class GetStatusResponseAnnouncement(BaseModel):
    title: str
    body: str


class GetStatusResponseLink(BaseModel):
    name: str
    url: AnyUrl


class GetErrorCodesResponseErrorCode(BaseModel):
    code: float
    name: str


class SupplyConstructionRequest(BaseModel):
    shipSymbol: str = Field(..., examples=["DODO-1"])
    """
    The symbol of the ship supplying construction materials.
    """
    tradeSymbol: TradeSymbol = Field(..., examples=["IRON_ORE"])
    """
    The symbol of the good to supply.
    """
    units: int = Field(..., examples=[10], ge=1)
    """
    Amount of units to supply.
    """


class DeliverContractRequest(BaseModel):
    shipSymbol: str
    """
    Symbol of a ship located in the destination to deliver a contract and that has a good to deliver in its cargo.
    """
    tradeSymbol: str = Field(..., examples=["IRON_ORE"])
    """
    The symbol of the good to deliver.
    """
    units: int = Field(..., examples=[10], ge=1)
    """
    Amount of units to deliver.
    """


class GetMyFactionsItem(BaseModel):
    symbol: str
    reputation: int


class PurchaseShipRequest(BaseModel):
    shipType: ShipType
    waypointSymbol: str
    """
    The symbol of the waypoint you want to purchase the ship at.
    """


class GetMyAccountResponseAccount(BaseModel):
    id: str
    email: str
    token: str | None = None
    createdAt: datetime


class JettisonRequest(BaseModel):
    symbol: TradeSymbol
    units: int = Field(..., ge=1)
    """
    Amount of units to jettison of this good.
    """


class JumpShipRequest(BaseModel):
    waypointSymbol: str
    """
    The symbol of the waypoint to jump to. The destination must be a connected waypoint.
    """


class CreateShipSystemScanResponse(BaseModel):
    cooldown: Cooldown
    systems: list[ScannedSystem]
    """
    List of scanned systems.
    """


class ScrapShipResponse(BaseModel):
    agent: Agent
    transaction: ScrapTransaction


class GetScrapShipResponse(BaseModel):
    transaction: ScrapTransaction


class NavigateShipRequest(BaseModel):
    waypointSymbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint to navigate/warp to.
    """


class WarpShipRequest(BaseModel):
    waypointSymbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint to navigate/warp to.
    """


class PurchaseCargoRequest(BaseModel):
    symbol: TradeSymbol
    units: int = Field(..., ge=1)
    """
    The number of units of the good to purchase.
    """


class ShipRefineRequestProduce(StrEnum):
    """
    The type of good to produce out of the refining process.
    """

    IRON = "IRON"
    COPPER = "COPPER"
    SILVER = "SILVER"
    GOLD = "GOLD"
    ALUMINUM = "ALUMINUM"
    PLATINUM = "PLATINUM"
    URANITE = "URANITE"
    MERITIUM = "MERITIUM"
    FUEL = "FUEL"


class ShipRefineResponseProduced(BaseModel):
    tradeSymbol: TradeSymbol
    """
    Symbol of the good.
    """
    units: int
    """
    Amount of units of the good.
    """


class ShipRefineResponseConsumed(BaseModel):
    tradeSymbol: TradeSymbol
    """
    Symbol of the good.
    """
    units: int
    """
    Amount of units of the good.
    """


class RefuelShipRequest(BaseModel):
    units: int | None = Field(None, examples=[100], ge=1)
    """
    The amount of fuel to fill in the ship's tanks. When not specified, the ship will be refueled to its maximum fuel capacity. If the amount specified is greater than the ship's remaining capacity, the ship will only be refueled to its maximum fuel capacity. The amount specified is not in market units but in ship fuel units.
    """
    fromCargo: bool | None = Field(False, examples=[False])
    """
    Wether to use the FUEL thats in your cargo or not.
    """


class GetRepairShipResponse(BaseModel):
    transaction: RepairTransaction


class SellCargoRequest(BaseModel):
    symbol: TradeSymbol
    units: int = Field(..., examples=[100], ge=1)
    """
    Amounts of units to sell of the selected good.
    """


class TransferCargoRequest(BaseModel):
    tradeSymbol: TradeSymbol
    units: int = Field(..., ge=1)
    """
    Amount of units to transfer.
    """
    shipSymbol: str
    """
    The symbol of the ship to transfer to.
    """


class InstallShipModuleRequest(BaseModel):
    symbol: str = Field(..., min_length=1)
    """
    The symbol of the module to install.
    """


class RemoveShipModuleRequest(BaseModel):
    symbol: str = Field(..., min_length=1)
    """
    The symbol of the module to remove.
    """


class InstallMountRequest(BaseModel):
    symbol: str = Field(..., min_length=1)
    """
    The symbol of the mount to install.
    """


class RemoveMountRequest(BaseModel):
    symbol: str = Field(..., min_length=1)
    """
    The symbol of the mount to remove.
    """


class PatchShipNavRequest(BaseModel):
    flightMode: ShipNavFlightMode | None = "CRUISE"


class RegisterRequest(BaseModel):
    symbol: str = Field(..., examples=["BADGER"], max_length=14, min_length=3, pattern="^[a-zA-Z0-9-_]+$")
    """
    Your desired agent symbol. This will be a unique name used to represent your agent, and will be the prefix for your ships.
    """
    faction: FactionSymbol


class FactionTrait(BaseModel):
    symbol: FactionTraitSymbol
    name: str
    """
    The name of the trait.
    """
    description: str
    """
    A description of the trait.
    """


class SystemWaypoint(BaseModel):
    """
    Waypoint details.
    """

    symbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint.
    """
    type: WaypointType
    x: int
    """
    Relative position of the waypoint on the system's x axis. This is not an absolute position in the universe.
    """
    y: int
    """
    Relative position of the waypoint on the system's y axis. This is not an absolute position in the universe.
    """
    orbitals: list[WaypointOrbital]
    """
    Waypoints that orbit this waypoint.
    """
    orbits: str | None = Field(None, min_length=1)
    """
    The symbol of the parent waypoint, if this waypoint is in orbit around another waypoint. Otherwise this value is undefined.
    """


class WaypointTrait(BaseModel):
    symbol: WaypointTraitSymbol
    name: str
    """
    The name of the trait.
    """
    description: str
    """
    A description of the trait.
    """


class WaypointModifier(BaseModel):
    symbol: WaypointModifierSymbol
    name: str
    """
    The name of the trait.
    """
    description: str
    """
    A description of the trait.
    """


class ConstructionMaterial(BaseModel):
    """
    The details of the required construction materials for a given waypoint under construction.
    """

    tradeSymbol: TradeSymbol
    required: int
    """
    The number of units required.
    """
    fulfilled: int
    """
    The number of units fulfilled toward the required amount.
    """


class ShipCargo(BaseModel):
    """
    Ship cargo details.
    """

    capacity: int = Field(..., ge=0)
    """
    The max number of items that can be stored in the cargo hold.
    """
    units: int = Field(..., ge=0)
    """
    The number of items currently stored in the cargo hold.
    """
    inventory: list[ShipCargoItem]
    """
    The items currently in the cargo hold.
    """


class MarketTransaction(BaseModel):
    """
    Result of a transaction with a market.
    """

    waypointSymbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint.
    """
    shipSymbol: str
    """
    The symbol of the ship that made the transaction.
    """
    tradeSymbol: str
    """
    The symbol of the trade good.
    """
    type: MarketTransactionType
    units: int = Field(..., ge=0)
    """
    The number of units of the transaction.
    """
    pricePerUnit: int = Field(..., ge=0)
    """
    The price per unit of the transaction.
    """
    totalPrice: int = Field(..., ge=0)
    """
    The total price of the transaction.
    """
    timestamp: datetime
    """
    The timestamp of the transaction.
    """


class MarketTradeGood(BaseModel):
    symbol: TradeSymbol
    type: MarketTradeGoodType
    tradeVolume: int = Field(..., ge=1)
    """
    This is the maximum number of units that can be purchased or sold at this market in a single trade for this good. Trade volume also gives an indication of price volatility. A market with a low trade volume will have large price swings, while high trade volume will be more resilient to price changes.
    """
    supply: SupplyLevel
    activity: ActivityLevel | None = None
    purchasePrice: int = Field(..., ge=0)
    """
    The price at which this good can be purchased from the market.
    """
    sellPrice: int = Field(..., ge=0)
    """
    The price at which this good can be sold to the market.
    """


class ShipFrame(BaseModel):
    """
    The frame of the ship. The frame determines the number of modules and mounting points of the ship, as well as base fuel capacity. As the condition of the frame takes more wear, the ship will become more sluggish and less maneuverable.
    """

    symbol: ShipFrameSymbol
    name: str
    """
    Name of the frame.
    """
    condition: float = Field(..., ge=0.0, le=1.0)
    """
    The repairable condition of a component. A value of 0 indicates the component needs significant repairs, while a value of 1 indicates the component is in near perfect condition. As the condition of a component is repaired, the overall integrity of the component decreases.
    """
    integrity: float = Field(..., ge=0.0, le=1.0)
    """
    The overall integrity of the component, which determines the performance of the component. A value of 0 indicates that the component is almost completely degraded, while a value of 1 indicates that the component is in near perfect condition. The integrity of the component is non-repairable, and represents permanent wear over time.
    """
    description: str
    """
    Description of the frame.
    """
    moduleSlots: int = Field(..., ge=0)
    """
    The amount of slots that can be dedicated to modules installed in the ship. Each installed module take up a number of slots, and once there are no more slots, no new modules can be installed.
    """
    mountingPoints: int = Field(..., ge=0)
    """
    The amount of slots that can be dedicated to mounts installed in the ship. Each installed mount takes up a number of points, and once there are no more points remaining, no new mounts can be installed.
    """
    fuelCapacity: int = Field(..., ge=0)
    """
    The maximum amount of fuel that can be stored in this ship. When refueling, the ship will be refueled to this amount.
    """
    requirements: ShipRequirements
    quality: float
    """
    The overall quality of the component, which determines the quality of the component. High quality components return more ships parts and ship plating when a ship is scrapped. But also require more of these parts to repair. This is transparent to the player, as the parts are bought from/sold to the marketplace.
    """


class ShipReactor(BaseModel):
    """
    The reactor of the ship. The reactor is responsible for powering the ship's systems and weapons.
    """

    symbol: ShipReactorSymbol
    name: str
    """
    Name of the reactor.
    """
    condition: float = Field(..., ge=0.0, le=1.0)
    """
    The repairable condition of a component. A value of 0 indicates the component needs significant repairs, while a value of 1 indicates the component is in near perfect condition. As the condition of a component is repaired, the overall integrity of the component decreases.
    """
    integrity: float = Field(..., ge=0.0, le=1.0)
    """
    The overall integrity of the component, which determines the performance of the component. A value of 0 indicates that the component is almost completely degraded, while a value of 1 indicates that the component is in near perfect condition. The integrity of the component is non-repairable, and represents permanent wear over time.
    """
    description: str
    """
    Description of the reactor.
    """
    powerOutput: int = Field(..., ge=1)
    """
    The amount of power provided by this reactor. The more power a reactor provides to the ship, the lower the cooldown it gets when using a module or mount that taxes the ship's power.
    """
    requirements: ShipRequirements
    quality: float
    """
    The overall quality of the component, which determines the quality of the component. High quality components return more ships parts and ship plating when a ship is scrapped. But also require more of these parts to repair. This is transparent to the player, as the parts are bought from/sold to the marketplace.
    """


class ShipEngine(BaseModel):
    """
    The engine determines how quickly a ship travels between waypoints.
    """

    symbol: ShipEngineSymbol
    name: str
    """
    The name of the engine.
    """
    condition: float = Field(..., ge=0.0, le=1.0)
    """
    The repairable condition of a component. A value of 0 indicates the component needs significant repairs, while a value of 1 indicates the component is in near perfect condition. As the condition of a component is repaired, the overall integrity of the component decreases.
    """
    integrity: float = Field(..., ge=0.0, le=1.0)
    """
    The overall integrity of the component, which determines the performance of the component. A value of 0 indicates that the component is almost completely degraded, while a value of 1 indicates that the component is in near perfect condition. The integrity of the component is non-repairable, and represents permanent wear over time.
    """
    description: str
    """
    The description of the engine.
    """
    speed: int = Field(..., ge=1)
    """
    The speed stat of this engine. The higher the speed, the faster a ship can travel from one point to another. Reduces the time of arrival when navigating the ship.
    """
    requirements: ShipRequirements
    quality: float
    """
    The overall quality of the component, which determines the quality of the component. High quality components return more ships parts and ship plating when a ship is scrapped. But also require more of these parts to repair. This is transparent to the player, as the parts are bought from/sold to the marketplace.
    """


class ShipModule(BaseModel):
    """
    A module can be installed in a ship and provides a set of capabilities such as storage space or quarters for crew. Module installations are permanent.
    """

    symbol: ShipModuleSymbol
    name: str
    """
    Name of this module.
    """
    description: str
    """
    Description of this module.
    """
    capacity: int | None = Field(None, ge=0)
    """
    Modules that provide capacity, such as cargo hold or crew quarters will show this value to denote how much of a bonus the module grants.
    """
    range: int | None = Field(None, ge=0)
    """
    Modules that have a range will such as a sensor array show this value to denote how far can the module reach with its capabilities.
    """
    requirements: ShipRequirements


class ShipMount(BaseModel):
    """
    A mount is installed on the exterier of a ship.
    """

    symbol: ShipMountSymbol
    name: str
    """
    Name of this mount.
    """
    description: str
    """
    Description of this mount.
    """
    strength: int | None = Field(None, ge=0)
    """
    Mounts that have this value, such as mining lasers, denote how powerful this mount's capabilities are.
    """
    deposits: list[ShipMountDeposit] | None = None
    """
    Mounts that have this value denote what goods can be produced from using the mount.
    """
    requirements: ShipRequirements


class ContractTerms(BaseModel):
    """
    The terms to fulfill the contract.
    """

    deadline: datetime
    """
    The deadline for the contract.
    """
    payment: ContractPayment
    deliver: list[ContractDeliverGood] | None = None
    """
    The cargo that needs to be delivered to fulfill the contract.
    """


class ShipRegistration(BaseModel):
    """
    The public registration information of the ship
    """

    name: str = Field(..., min_length=1)
    """
    The agent's registered name of the ship
    """
    factionSymbol: str = Field(..., min_length=1)
    """
    The symbol of the faction the ship is registered with
    """
    role: ShipRole


class ShipNavRoute(BaseModel):
    """
    The routing information for the ship's most recent transit or current location.
    """

    destination: ShipNavRouteWaypoint
    origin: ShipNavRouteWaypoint
    departureTime: datetime
    """
    The date time of the ship's departure.
    """
    arrival: datetime
    """
    The date time of the ship's arrival. If the ship is in-transit, this is the expected time of arrival.
    """


class ShipCrew(BaseModel):
    """
    The ship's crew service and maintain the ship's systems and equipment.
    """

    current: int
    """
    The current number of crew members on the ship.
    """
    required: int
    """
    The minimum number of crew members required to maintain the ship.
    """
    capacity: int
    """
    The maximum number of crew members the ship can support.
    """
    rotation: ShipCrewRotation
    morale: int = Field(..., ge=0, le=100)
    """
    A rough measure of the crew's morale. A higher morale means the crew is happier and more productive. A lower morale means the ship is more prone to accidents.
    """
    wages: int = Field(..., ge=0)
    """
    The amount of credits per crew member paid per hour. Wages are paid when a ship docks at a civilized waypoint.
    """


class ShipFuel(BaseModel):
    """
    Details of the ship's fuel tanks including how much fuel was consumed during the last transit or action.
    """

    current: int = Field(..., ge=0)
    """
    The current amount of fuel in the ship's tanks.
    """
    capacity: int = Field(..., ge=0)
    """
    The maximum amount of fuel the ship's tanks can hold.
    """
    consumed: ShipFuelConsumed | None = None


class Extraction(BaseModel):
    """
    Extraction details.
    """

    shipSymbol: str = Field(..., min_length=1)
    """
    Symbol of the ship that executed the extraction.
    """
    yield_: ExtractionYield = Field(..., alias="yield")


class ShipConditionEvent(BaseModel):
    """
    An event that represents damage or wear to a ship's reactor, frame, or engine, reducing the condition of the ship.
    """

    symbol: ShipConditionEventSymbol
    component: ShipConditionEventComponent
    name: str
    """
    The name of the event.
    """
    description: str
    """
    A description of the event.
    """


class Survey(BaseModel):
    """
    A resource survey of a waypoint, detailing a specific extraction location and the types of resources that can be found there.
    """

    signature: str = Field(..., min_length=1)
    """
    A unique signature for the location of this survey. This signature is verified when attempting an extraction using this survey.
    """
    symbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint that this survey is for.
    """
    deposits: list[SurveyDeposit]
    """
    A list of deposits that can be found at this location. A ship will extract one of these deposits when using this survey in an extraction request. If multiple deposits of the same type are present, the chance of extracting that deposit is increased.
    """
    expiration: datetime
    """
    The date and time when the survey expires. After this date and time, the survey will no longer be available for extraction.
    """
    size: SurveySize


class ScannedWaypoint(BaseModel):
    """
    A waypoint that was scanned by a ship.
    """

    symbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint.
    """
    type: WaypointType
    systemSymbol: str = Field(..., min_length=1)
    """
    The symbol of the system.
    """
    x: int
    """
    Position in the universe in the x axis.
    """
    y: int
    """
    Position in the universe in the y axis.
    """
    orbitals: list[WaypointOrbital]
    """
    List of waypoints that orbit this waypoint.
    """
    faction: WaypointFaction | None = None
    traits: list[WaypointTrait]
    """
    The traits of the waypoint.
    """
    chart: Chart | None = None


class Siphon(BaseModel):
    """
    Siphon details.
    """

    shipSymbol: str = Field(..., min_length=1)
    """
    Symbol of the ship that executed the siphon.
    """
    yield_: SiphonYield = Field(..., alias="yield")


class GetStatusResponseLeaderboards(BaseModel):
    mostCredits: list[GetStatusResponseLeaderboardsMostCredit]
    """
    Top agents with the most credits.
    """
    mostSubmittedCharts: list[GetStatusResponseLeaderboardsMostSubmittedChart]
    """
    Top agents with the most charted submitted.
    """


class GetErrorCodesResponse(BaseModel):
    """
    Fetched error codes successfully.
    """

    errorCodes: list[GetErrorCodesResponseErrorCode]


class GetMyAccountResponse(BaseModel):
    account: GetMyAccountResponseAccount


class ExtractResourcesResponse(BaseModel):
    extraction: Extraction
    cooldown: Cooldown
    cargo: ShipCargo
    modifiers: list[WaypointModifier] | None = None
    events: list[ShipConditionEvent]


class ExtractResourcesWithSurveyResponse(BaseModel):
    extraction: Extraction
    cooldown: Cooldown
    cargo: ShipCargo
    modifiers: list[WaypointModifier] | None = None
    events: list[ShipConditionEvent]


class JettisonResponse(BaseModel):
    cargo: ShipCargo


class CreateShipWaypointScanResponse(BaseModel):
    cooldown: Cooldown
    waypoints: list[ScannedWaypoint]
    """
    List of scanned waypoints.
    """


class PurchaseCargoResponse(BaseModel):
    cargo: ShipCargo
    transaction: MarketTransaction
    agent: Agent


class ShipRefineRequest(BaseModel):
    produce: ShipRefineRequestProduce


class ShipRefineResponse(BaseModel):
    cargo: ShipCargo
    cooldown: Cooldown
    produced: list[ShipRefineResponseProduced]
    """
    Goods that were produced by this refining process.
    """
    consumed: list[ShipRefineResponseConsumed]
    """
    Goods that were consumed during this refining process.
    """


class RefuelShipResponse(BaseModel):
    agent: Agent
    fuel: ShipFuel
    cargo: ShipCargo | None = None
    transaction: MarketTransaction


class SellCargoResponse(BaseModel):
    cargo: ShipCargo
    transaction: MarketTransaction
    agent: Agent


class SiphonResourcesResponse(BaseModel):
    siphon: Siphon
    cooldown: Cooldown
    cargo: ShipCargo
    events: list[ShipConditionEvent]


class CreateSurveyResponse(BaseModel):
    cooldown: Cooldown
    surveys: list[Survey]
    """
    Surveys created by this action.
    """


class TransferCargoResponse(BaseModel):
    cargo: ShipCargo
    targetCargo: ShipCargo


class InstallShipModuleResponse(BaseModel):
    agent: Agent
    modules: list[ShipModule]
    cargo: ShipCargo
    transaction: ShipModificationTransaction


class RemoveShipModuleResponse(BaseModel):
    agent: Agent
    modules: list[ShipModule]
    cargo: ShipCargo
    transaction: ShipModificationTransaction


class InstallMountResponse(BaseModel):
    agent: Agent
    mounts: list[ShipMount]
    """
    List of installed mounts after the installation of the new mount.
    """
    cargo: ShipCargo
    transaction: ShipModificationTransaction


class RemoveMountResponse(BaseModel):
    agent: Agent
    mounts: list[ShipMount]
    """
    List of installed mounts after the removal of the selected mount.
    """
    cargo: ShipCargo
    transaction: ShipModificationTransaction


class Faction(BaseModel):
    """
    Faction details.
    """

    symbol: FactionSymbol
    name: str = Field(..., min_length=1)
    """
    Name of the faction.
    """
    description: str = Field(..., min_length=1)
    """
    Description of the faction.
    """
    headquarters: str | None = Field(None, min_length=1)
    """
    The waypoint in which the faction's HQ is located in.
    """
    traits: list[FactionTrait]
    """
    List of traits that define this faction.
    """
    isRecruiting: bool
    """
    Whether or not the faction is currently recruiting new agents.
    """


class System(BaseModel):
    """
    System details.
    """

    constellation: str | None = None
    """
    The constellation that the system is part of.
    """
    symbol: str = Field(..., min_length=1)
    """
    The symbol of the system.
    """
    sectorSymbol: str = Field(..., min_length=1)
    """
    The symbol of the sector.
    """
    type: SystemType
    x: int
    """
    Relative position of the system in the sector in the x axis.
    """
    y: int
    """
    Relative position of the system in the sector in the y axis.
    """
    waypoints: list[SystemWaypoint]
    """
    Waypoints in this system.
    """
    factions: list[SystemFaction]
    """
    Factions that control this system.
    """
    name: str | None = None
    """
    The name of the system.
    """


class Waypoint(BaseModel):
    """
    A waypoint is a location that ships can travel to such as a Planet, Moon or Space Station.
    """

    symbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint.
    """
    type: WaypointType
    systemSymbol: str = Field(..., min_length=1)
    """
    The symbol of the system.
    """
    x: int
    """
    Relative position of the waypoint on the system's x axis. This is not an absolute position in the universe.
    """
    y: int
    """
    Relative position of the waypoint on the system's y axis. This is not an absolute position in the universe.
    """
    orbitals: list[WaypointOrbital]
    """
    Waypoints that orbit this waypoint.
    """
    orbits: str | None = Field(None, min_length=1)
    """
    The symbol of the parent waypoint, if this waypoint is in orbit around another waypoint. Otherwise this value is undefined.
    """
    faction: WaypointFaction | None = None
    traits: list[WaypointTrait]
    """
    The traits of the waypoint.
    """
    modifiers: list[WaypointModifier] | None = None
    """
    The modifiers of the waypoint.
    """
    chart: Chart | None = None
    isUnderConstruction: bool
    """
    True if the waypoint is under construction.
    """


class Construction(BaseModel):
    """
    The construction details of a waypoint.
    """

    symbol: str
    """
    The symbol of the waypoint.
    """
    materials: list[ConstructionMaterial]
    """
    The materials required to construct the waypoint.
    """
    isComplete: bool
    """
    Whether the waypoint has been constructed.
    """


class Market(BaseModel):
    """
    Market details.
    """

    symbol: str
    """
    The symbol of the market. The symbol is the same as the waypoint where the market is located.
    """
    exports: list[TradeGood]
    """
    The list of goods that are exported from this market.
    """
    imports: list[TradeGood]
    """
    The list of goods that are sought as imports in this market.
    """
    exchange: list[TradeGood]
    """
    The list of goods that are bought and sold between agents at this market.
    """
    transactions: list[MarketTransaction] | None = None
    """
    The list of recent transactions at this market. Visible only when a ship is present at the market.
    """
    tradeGoods: list[MarketTradeGood] | None = None
    """
    The list of goods that are traded at this market. Visible only when a ship is present at the market.
    """


class ShipyardShip(BaseModel):
    """
    Ship details available at a shipyard.
    """

    type: ShipType
    name: str
    """
    Name of the ship.
    """
    description: str
    """
    Description of the ship.
    """
    activity: ActivityLevel | None = None
    supply: SupplyLevel
    purchasePrice: int
    """
    The purchase price of the ship.
    """
    frame: ShipFrame
    reactor: ShipReactor
    engine: ShipEngine
    modules: list[ShipModule]
    """
    Modules installed in this ship.
    """
    mounts: list[ShipMount]
    """
    Mounts installed in this ship.
    """
    crew: ShipyardShipCrew


class Contract(BaseModel):
    """
    Contract details.
    """

    id: str = Field(..., min_length=1)
    """
    ID of the contract.
    """
    factionSymbol: str = Field(..., min_length=1)
    """
    The symbol of the faction that this contract is for.
    """
    type: ContractType
    terms: ContractTerms
    accepted: bool
    """
    Whether the contract has been accepted by the agent
    """
    fulfilled: bool
    """
    Whether the contract has been fulfilled
    """
    expiration: datetime = Field(..., deprecated=True)
    """
    Deprecated in favor of deadlineToAccept
    """
    deadlineToAccept: datetime | None = None
    """
    The time at which the contract is no longer available to be accepted
    """


class ShipNav(BaseModel):
    """
    The navigation information of the ship.
    """

    systemSymbol: str = Field(..., min_length=1)
    """
    The symbol of the system.
    """
    waypointSymbol: str = Field(..., min_length=1)
    """
    The symbol of the waypoint.
    """
    route: ShipNavRoute
    status: ShipNavStatus
    flightMode: ShipNavFlightMode


class ScannedShip(BaseModel):
    """
    The ship that was scanned. Details include information about the ship that could be detected by the scanner.
    """

    symbol: str
    """
    The globally unique identifier of the ship.
    """
    registration: ShipRegistration
    nav: ShipNav
    frame: ScannedShipFrame | None = None
    reactor: ScannedShipReactor | None = None
    engine: ScannedShipEngine
    mounts: list[ScannedShipMount] | None = None
    """
    List of mounts installed in the ship.
    """


class GetStatusResponse(BaseModel):
    """
    Fetched status successfully.
    """

    status: str
    """
    The current status of the game server.
    """
    version: str
    """
    The current version of the API.
    """
    resetDate: str
    """
    The date when the game server was last reset.
    """
    description: str
    stats: GetStatusResponseStats
    health: GetStatusResponseHealth
    leaderboards: GetStatusResponseLeaderboards
    serverResets: GetStatusResponseServerResets
    announcements: list[GetStatusResponseAnnouncement]
    links: list[GetStatusResponseLink]


class SupplyConstructionResponse(BaseModel):
    construction: Construction
    cargo: ShipCargo


class AcceptContractResponse(BaseModel):
    contract: Contract
    agent: Agent


class FulfillContractResponse(BaseModel):
    contract: Contract
    agent: Agent


class DeliverContractResponse(BaseModel):
    contract: Contract
    cargo: ShipCargo


class CreateChartResponse(BaseModel):
    chart: Chart
    waypoint: Waypoint
    transaction: ChartTransaction
    agent: Agent


class NegotiateContractResponse(BaseModel):
    contract: Contract


class DockShipResponse(BaseModel):
    nav: ShipNav


class JumpShipResponse(BaseModel):
    nav: ShipNav
    cooldown: Cooldown
    transaction: MarketTransaction
    agent: Agent


class CreateShipShipScanResponse(BaseModel):
    cooldown: Cooldown
    ships: list[ScannedShip]
    """
    List of scanned ships.
    """


class NavigateShipResponse(BaseModel):
    nav: ShipNav
    fuel: ShipFuel
    events: list[ShipConditionEvent]


class WarpShipResponse(BaseModel):
    nav: ShipNav
    fuel: ShipFuel
    events: list[ShipConditionEvent]


class OrbitShipResponse(BaseModel):
    nav: ShipNav


class PatchShipNavResponse(BaseModel):
    nav: ShipNav
    fuel: ShipFuel
    events: list[ShipConditionEvent]


class Shipyard(BaseModel):
    """
    Shipyard details.
    """

    symbol: str = Field(..., min_length=1)
    """
    The symbol of the shipyard. The symbol is the same as the waypoint where the shipyard is located.
    """
    shipTypes: list[ShipyardShipType]
    """
    The list of ship types available for purchase at this shipyard.
    """
    transactions: list[ShipyardTransaction] | None = None
    """
    The list of recent transactions at this shipyard.
    """
    ships: list[ShipyardShip] | None = None
    """
    The ships that are currently available for purchase at the shipyard.
    """
    modificationsFee: int
    """
    The fee to modify a ship at this shipyard. This includes installing or removing modules and mounts on a ship. In the case of mounts, the fee is a flat rate per mount. In the case of modules, the fee is per slot the module occupies.
    """


class Ship(BaseModel):
    """
    Ship details.
    """

    symbol: str
    """
    The globally unique identifier of the ship in the following format: `[AGENT_SYMBOL]-[HEX_ID]`
    """
    registration: ShipRegistration
    nav: ShipNav
    crew: ShipCrew
    frame: ShipFrame
    reactor: ShipReactor
    engine: ShipEngine
    modules: list[ShipModule]
    """
    Modules installed in this ship.
    """
    mounts: list[ShipMount]
    """
    Mounts installed in this ship.
    """
    cargo: ShipCargo
    fuel: ShipFuel
    cooldown: Cooldown


class PurchaseShipResponse(BaseModel):
    ship: Ship
    agent: Agent
    transaction: ShipyardTransaction


class RepairShipResponse(BaseModel):
    agent: Agent
    ship: Ship
    transaction: RepairTransaction


class RegisterResponse(BaseModel):
    token: str
    """
    A Bearer token for accessing secured API endpoints.
    """
    agent: Agent
    faction: Faction
    contract: Contract
    ships: list[Ship]
