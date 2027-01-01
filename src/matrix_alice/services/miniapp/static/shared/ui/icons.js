import { svg } from "./svg.js";

/* Icons drawn for the Mini App. */
const ICONS = {
  today: '<path d="M12 3.5v2M12 18.5v2M3.5 12h2M18.5 12h2M6 6l1.4 1.4M16.6 16.6 18 18M6 18l1.4-1.4M16.6 7.4 18 6"/><circle cx="12" cy="12" r="3.8"/>',
  work: '<rect x="3.5" y="7.5" width="17" height="12" rx="3"/><path d="M9 7.5V6a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v1.500M3.500 12.500h17"/>',
  agents: '<rect x="5" y="8" width="14" height="11" rx="4"/><path d="M12 4v4M9 13h.01M15 13h.01M9.500 16h5M8 19v2M16 19v2"/>',
  system: '<path d="M3 12h4l2.500-6 5 12 2.500-6H21"/>',
  calendar: '<rect x="4" y="5" width="16" height="15" rx="3"/><path d="M8 3.500V7M16 3.500V7M4 10h16"/>',
  plan: '<rect x="4" y="4" width="16" height="16" rx="5"/><path d="m8.5 12 2.4 2.4 4.8-5"/>',
  weather: '<path d="M7.5 18.5h9a4 4 0 0 0 .5-7.97A5.5 5.5 0 0 0 6.3 11.6 3.5 3.5 0 0 0 7.500 18.500Z"/>',
  speaker: '<rect x="6" y="3" width="12" height="18" rx="5"/><circle cx="12" cy="14" r="3"/><path d="M10 7h4"/>',
  more: '<circle cx="5.500" cy="12" r="1.600"/><circle cx="12" cy="12" r="1.600"/><circle cx="18.500" cy="12" r="1.600"/>',
  server: '<rect x="4" y="4" width="16" height="7" rx="2.500"/><rect x="4" y="13" width="16" height="7" rx="2.500"/><path d="M8 7.500h.01M8 16.500h.01"/>',
  folder: '<path d="M4 7.500A2.500 2.500 0 0 1 6.500 5h3l2 2h6A2.500 2.500 0 0 1 20 9.500v7A2.500 2.500 0 0 1 17.500 19h-11A2.500 2.500 0 0 1 4 16.500Z"/>',
  memory: '<path d="M7 4h10a2 2 0 0 1 2 2v14l-7-3.800L5 20V6a2 2 0 0 1 2-2Z"/>',
  settings: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  chat: '<path d="M4 12c0-4.400 3.600-7.500 8-7.500s8 3.100 8 7.500-3.600 7.500-8 7.500a9 9 0 0 1-2.800-.44L5 20.500l.9-3.400A7 7 0 0 1 4 12Z"/>',
  bell: '<path d="M6.500 10a5.500 5.500 0 0 1 11 0c0 4 1.500 5.500 2 6h-15c.5-.5 2-2 2-6ZM10 19.500a2.200 2.200 0 0 0 4 0"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  check: '<path d="m5 12.500 4.500 4.500L19 7.500"/>',
  alert: '<path d="M12 4 2.800 19.500h18.400ZM12 10v4M12 17h.01"/>',
  key: '<circle cx="8" cy="12" r="4"/><path d="M12 12h9M17 12v3"/>',
  question: '<path d="M9 9a3 3 0 1 1 4.500 2.600c-1 .6-1.500 1.200-1.500 2.400M12 18h.01"/><circle cx="12" cy="12" r="9.500"/>',
  target: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3.500"/>',
  bolt: '<path d="M13 3 5 13.500h6L11 21l8-10.500h-6Z"/>',
  chevron: '<path d="m9 5 7 7-7 7"/>',
  refresh: '<path d="M19 12a7 7 0 1 1-2.100-5M19 4v4h-4"/>',
  send: '<path d="M12 19V5M6 11l6-6 6 6"/>',
  trash: '<path d="M5 7h14M10 7V4.500h4V7M7 7l1 12.500h8L17 7"/>',
  prev: '<path d="M18 6v12l-8.500-6ZM6.500 6v12" fill="currentColor"/>',
  next: '<path d="M6 6v12l8.500-6ZM17.500 6v12" fill="currentColor"/>',
  play: '<path d="M8 5.500v13l11-6.500Z" fill="currentColor"/>',
  pause: '<path d="M8.500 5.500v13M15.500 5.500v13" stroke-width="3.200"/>',
  stop: '<rect x="7" y="7" width="10" height="10" rx="2" fill="currentColor"/>',
  minus: '<path d="M5 12h14"/>',
  wave: '<path d="M4 12h.01M8 8v8M12 5v14M16 8v8M20 12h.01"/>',
  moon: '<path d="M19 14.500A8 8 0 0 1 9.500 5a8 8 0 1 0 9.500 9.500Z"/>',
  pin: '<path d="M12 21c4-4.500 6-7.800 6-11a6 6 0 0 0-12 0c0 3.200 2 6.500 6 11Z"/><circle cx="12" cy="10" r="2"/>',
  drop: '<path d="M12 3.500c3.500 4.200 5.500 7.200 5.500 10a5.500 5.500 0 0 1-11 0c0-2.800 2-5.800 5.500-10Z"/>',
  wind: '<path d="M3 9h11a2.500 2.500 0 1 0-2.500-2.500M3 13h15a2.500 2.500 0 1 1-2.500 2.500M3 17h7"/>',
  search: '<circle cx="11" cy="11" r="6.500"/><path d="m16 16 4.500 4.500"/>',
  lock: '<rect x="5" y="10" width="14" height="10" rx="3"/><path d="M8.500 10V8a3.500 3.500 0 0 1 7 0v2"/>',
};

export const icon = (name) => {
  const el = svg(ICONS[name] || "", "0 0 24 24");
  el.setAttribute("width", "22");
  el.setAttribute("height", "22");
  return el;
};
