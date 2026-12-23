// The settings' labels and hints as a person says them, laid over a kind's params schema.
const LABELS = {
  min_profit: ['Least profit per round', 'Skip rounds expected to earn less. Empty: the usual minimum.'],
  credit_reserve: ['Credits to keep', 'Never spends below this.'],
  price_max_age: ['Ignore prices older than (seconds)', 'Empty: the usual age limit.'],
  burn: ['Fly fast where it pays', 'Uses twice the fuel.'],
  cross_system: ['Trade with linked systems', 'Also buys and sells through our jump gate.'],
  jump_cooldown: ['Assumed jump wait (seconds)', 'Empty: the usual estimate.'],
  system: ['System', 'Empty: where the first ship is.'],
  refresh: ['Seconds between price rounds', 'Empty: 900.'],
  transports_wanted: ['Transports to borrow', ''],
  time_value: ["Worth of a ship's second (credits)", 'Weighs speed against fuel.'],
  max_trips: ['Stop after this many trips', 'Empty: keep going.'],
  hauler_speed: ["Transport's speed to plan with", ''],
  hauler_capacity: ["Transport's hold to plan with", ''],
  min_value_share: ['Least share of the value to keep a survey', ''],
  contract_id: ['Contract', 'Empty: the current one, or a new one.'],
  negotiate: ['Ask for new contracts', ''],
  max_unit_price: ['Highest price per unit', 'Never buys above this. Empty: no limit.'],
  extraction: ['Use our extraction', 'auto: our mines may bring part of the goods. never: buy only.'],
  borrow: ['Ships it may borrow', ''],
  market: ['Market to supply', 'A waypoint in the command ship\'s system.'],
  good: ['Good', ''],
  units: ['Units to deliver', ''],
  source: ['Where the goods come from', ''],
  max_loss_per_unit: ['Largest loss per unit', 'Stops buying once a unit would lose more than this.'],
  max_total_loss: ['Largest loss in total', 'Stops once it has lost this much.'],
  gate: ['Jump gate', 'Empty: our system\'s gate.'],
  max_probe_price: ['Highest price per probe', ''],
  probes_per_system: ['Probes per system', 'Empty: one for each unclaimed neighbour.'],
  max_probes: ['Most probes bought per arrival', ''],
  max_systems: ['Stop after this many systems', ''],
  max_depth: ['Most jumps from home', ''],
  keep_scouting: ['Keep prices fresh afterwards', ''],
  poll: ['Seconds between checks', ''],
  waypoint: ['Waypoint', 'For example X1-KV42-A1.'],
  goods: ['Goods to look for', ''],
  target: ['Surveys wanted', ''],
  max_surveys: ['Most surveys', ''],
  min_validity: ['Least time a survey must still last (seconds)', ''],
  drift: ['Drift if fuel is out of reach', 'For far sites: slow, but it gets back.'],
  one_way: ['Drift home (old setting)', ''],
  dock: ['Dock on arrival', ''],
  jump: ['Jump to another system', 'Goes through our jump gate.'],
  via: ['Stops on the way', ''],
  then: ['After arrival', 'As JSON: {"hold": true}, or {"job": …, "params": {…}}.'],
  stay: ['Stay there until stopped', ''],
  unique: ['Only if no other ship stays there', ''],
};

export function labelled(schema) {
  const properties = Object.fromEntries(Object.entries(schema?.properties || {}).map(([name, sub]) => {
    const found = LABELS[name];
    return [name, found ? { ...sub, title: found[0], description: found[1] } : sub];
  }));
  return { ...schema, properties };
}
