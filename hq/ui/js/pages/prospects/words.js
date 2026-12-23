// Waypoints as prospects name them: bare, unless what is listed spans more than one system.
const systemOf = (symbol) => String(symbol).split('-').slice(0, 2).join('-');

export function namer(symbols) {
  const several = new Set(symbols.map(systemOf)).size > 1;
  return (symbol) => {
    const [, system, waypoint] = String(symbol).split('-');
    if (!waypoint) return symbol;
    return several ? `${system}·${waypoint}` : waypoint;
  };
}
