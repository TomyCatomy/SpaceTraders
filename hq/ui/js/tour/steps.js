// The tour's steps: the route each one opens, the data-tour target it marks (and the one to fall back on), its words.
// `fallbackText` is said instead of `text` when `needs` (else the target) is not on the page.
import { href } from '../router.js';

export const STEPS = [
  { route: href('bridge'), target: 'chart', needs: 'starchart', title: 'The bridge',
    text: 'This is your ships’ system, drawn from real positions with the middle spread out. Ships are the coloured '
      + 'marks; a solid line is the way flown, a dotted one the way still to go. Drag to move, scroll or pinch to '
      + 'zoom.',
    fallbackText: 'This is where the chart of your ships’ system is drawn, once there are ships and it has been read.' },
  { route: href('bridge'), target: 'key', fallback: 'chart', title: 'What the marks mean', marks: true,
    text: 'A colour means the same on every page. Key shows the ship shapes and explains the places on the chart.',
    fallbackText: 'A colour means the same on every page.' },
  { route: href('bridge'), target: 'horizon', title: 'Arrivals',
    text: 'Every ship arriving within the hour slides left towards Now. The small ticks are ships cooling down before '
      + 'they can act again. A crowded left edge means a lot is about to happen.' },
  { route: href('bridge'), target: 'attention', fallback: 'rail', title: 'Attention',
    text: 'What needs you: stuck or failed work, idle ships and long waits. Each item says what happened, and its '
      + 'button deals with it or shows you why. The count at the top of every page is this same list.',
    fallbackText: 'What needs you is listed here: stuck or failed work, idle ships and long waits.' },
  { route: href('fleet'), target: 'fleet-find', fallback: 'fleet-list', title: 'Fleet: find a ship',
    text: 'Search by ship, place or job. Open a row to see its fuel, cargo and earnings. An idle ship can be held '
      + 'back there, and a held one released.',
    fallbackText: 'Your ships are listed here once HQ has scanned the fleet, each with its job and where it is.' },
  { route: href('operations'), target: 'operations-list', fallback: 'operations-page', title: 'Operations',
    text: 'An operation is a job that runs by itself: trading, mining, a contract. Open one to add or remove ships, '
      + 'change its settings, pause it or stop it.' },
  { route: href('operations', null, { start: 1 }), target: 'kinds', fallback: 'start-page', title: 'Start an operation',
    text: 'Pick a kind, choose its ships, fill in what it asks for. Nothing starts until you press the start button '
      + 'at the end.',
    fallbackText: 'An operation is started here. Nothing starts until you press the start button.' },
  { route: href('markets'), target: 'market-board', fallback: 'markets-page', title: 'Markets',
    text: 'What each market pays and charges, as last seen by a ship there. At the right, each good’s best spread: '
      + 'the difference between buying and selling it. Pick a good for its price history.',
    fallbackText: 'What each market pays and charges shows here once a ship has been there.' },
  { route: href('prospects'), target: 'prospects-list', fallback: 'prospects-page', title: 'Prospects',
    text: 'What would earn most per hour, estimated from those prices. Open one to see how the estimate was made and '
      + 'to start it.',
    fallbackText: 'What would earn most per hour is ranked here once market prices have been read.' },
  { route: href('money'), target: 'money-head', title: 'Money',
    text: 'What you have, what is reserved for running plans, and what is free to spend. Below: which operations '
      + 'earned it.' },
  { route: href('automation'), target: 'rules', needs: 'rule-list', fallback: 'automation-page', title: 'Automation',
    text: 'Rules give idle ships work. They are tried from the top, and the first that can act wins. '
      + '“Which ships now?” on a rule shows what it would take before you rely on it.',
    fallbackText: 'Rules give idle ships work. They are tried from the top, and the first that can act wins.' },
  { route: href('health'), target: 'load', fallback: 'health-page', title: 'Health',
    text: 'How much of the game’s request limit you use, anything stuck, and the event log. Look here first when '
      + 'ships seem slow. That is the tour; the Tour button opens it again.' },
];

export const MARKS = [
  ['working', 'Working', 'doing its job'],
  ['incoming', 'Incoming', 'bought or handed over, on its way to a job'],
  ['idle', 'Idle', 'free, no job'],
  ['held', 'Held', 'kept back, paused or waiting'],
  ['alert', 'Failing', 'something failed'],
];
