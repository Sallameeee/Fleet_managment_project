// The product's own icon set: one 20-pixel grid, one 1.6 stroke, drawn for
// transport. Used where a picture is faster than the word beside it (the menu,
// map controls, row actions) and never as decoration.

import type { ReactElement } from "react";

const P = {
  today: <><path d="M3.5 13a6.5 6.5 0 0 1 13 0" /><path d="M1.8 13h16.4M6 16.2h8M10 3v1.6M4 5.6l1.1 1.1M16 5.6l-1.1 1.1" /></>,
  map: <><path d="m2.8 5.2 4.6-1.8 5.2 1.9 4.6-1.8v11.3l-4.6 1.8-5.2-1.9-4.6 1.8V5.2Z" /><path d="M7.4 3.6v11M12.6 5.4v11" /></>,
  trips: <><circle cx="4.6" cy="15.4" r="1.9" /><circle cx="15.4" cy="4.6" r="1.9" /><path d="M6.6 15.4h5.6a2.7 2.7 0 0 0 0-5.4H7.8a2.7 2.7 0 0 1 0-5.4h5.6" /></>,
  bell: <><path d="M15 8.3a5 5 0 0 0-10 0c0 4.6-1.8 5.9-1.8 5.9h13.6S15 12.9 15 8.3Z" /><path d="M8.5 16.9a1.7 1.7 0 0 0 3 0" /></>,
  wheel: <><circle cx="10" cy="10" r="7.2" /><circle cx="10" cy="10" r="1.7" /><path d="M2.9 9.2h5.5M11.6 9.2h5.5M10 11.7v5.4" /></>,
  report: <><path d="M4.5 2.8h7.7l3.3 3.4v11H4.5Z" /><path d="M7.2 13.9v-2.6M10 13.9V8.6M12.8 13.9v-3.8" /></>,
  home: <path d="M3 9.6 10 3.4l7 6.2M4.9 8v8.7h10.2V8M8.3 16.7v-4.5h3.4v4.5" />,
  bus: <><rect x="3.5" y="2.9" width="13" height="12.2" rx="2.2" /><path d="M3.5 9.5h13M6.2 15.1v2M13.8 15.1v2M6.4 12.3h.01M13.6 12.3h.01" /></>,
  route: <><path d="M10 17.2s-5.2-4.5-5.2-8.8a5.2 5.2 0 0 1 10.4 0c0 4.3-5.2 8.8-5.2 8.8Z" /><circle cx="10" cy="8.4" r="1.8" /></>,
  schedule: <><rect x="2.9" y="3.9" width="14.2" height="13.2" rx="1.8" /><path d="M2.9 7.9h14.2M6.6 2.3v3M13.4 2.3v3M6.2 11h3.2M6.2 13.9h6.6" /></>,
  person: <><circle cx="10" cy="6.5" r="3.2" /><path d="M3.6 17.2c.6-3.4 3.2-5.2 6.4-5.2s5.8 1.8 6.4 5.2" /></>,
  people: <><circle cx="7.5" cy="6.9" r="2.8" /><path d="M2 16.6c.5-3 2.7-4.6 5.5-4.6s5 1.6 5.5 4.6M13 4.3a2.7 2.7 0 0 1 0 5.2M15 12.3c1.7.6 2.7 2 3 4.3" /></>,
  check: <path d="m4 10.6 4 4 8-8.8" />,
  attendance: <><rect x="4" y="3.5" width="12" height="14" rx="1.7" /><path d="M7.5 2.3h5v2.6h-5zM7.2 11.4l2 2 3.7-4.1" /></>,
  inbox: <><path d="M2.9 11.4 5.3 4h9.4l2.4 7.4v4.7H2.9Z" /><path d="M2.9 11.4h4l1.2 2.2h3.8l1.2-2.2h4" /></>,
  book: <><path d="M4 4.6A1.8 1.8 0 0 1 5.8 2.8H16v12H5.8A1.8 1.8 0 0 0 4 16.6Z" /><path d="M4 16.6a1.8 1.8 0 0 0 1.8 1.4H16M8 6.6h4.6" /></>,
  sliders: <><path d="M3 6h6.2M13 6h4M3 14h3.2M10 14h7" /><circle cx="11.1" cy="6" r="1.9" /><circle cx="8.1" cy="14" r="1.9" /></>,
  play: <path d="M6 3.9v12.2l9.8-6.1L6 3.9Z" />,
  search: <><circle cx="8.8" cy="8.8" r="5.3" /><path d="m12.8 12.8 4.2 4.2" /></>,
  chevron: <path d="m5.5 7.8 4.5 4.5 4.5-4.5" />,
  next: <path d="m7.8 5 4.7 5-4.7 5" />,
  back: <path d="M16.5 10h-13M8.3 5l-4.9 5 4.9 5" />,
  close: <path d="m5 5 10 10M15 5 5 15" />,
  plus: <path d="M10 4v12M4 10h12" />,
  more: <path d="M4.5 10h.01M10 10h.01M15.5 10h.01" strokeWidth="2.6" />,
  menu: <path d="M3 5.5h14M3 10h14M3 14.5h14" />,
  phone: <path d="M4.3 3.2h3l1.5 3.9-1.9 1.3a9 9 0 0 0 4.7 4.7l1.3-1.9 3.9 1.5v3a1.5 1.5 0 0 1-1.6 1.5A13.3 13.3 0 0 1 2.8 4.8a1.5 1.5 0 0 1 1.5-1.6Z" />,
  mail: <><rect x="2.7" y="4.4" width="14.6" height="11.2" rx="1.7" /><path d="m3 5.8 7 5 7-5" /></>,
  edit: <path d="M3.6 16.4h3.1l9.3-9.3-3.1-3.1-9.3 9.3v3.1ZM11.2 5.7l3.1 3.1" />,
  trash: <><path d="M3.6 5.6h12.8M7.9 5.6V3.5h4.2v2.1M5.3 5.6l.7 11h8l.7-11M8.4 8.7v4.8M11.6 8.7v4.8" /></>,
  key: <><circle cx="6.8" cy="13.2" r="3.5" /><path d="m9.3 10.7 7-7M13.2 6.8l2.3 2.3" /></>,
  copy: <><rect x="7" y="7" width="10" height="10" rx="1.7" /><path d="M13 4.5v-.1A1.4 1.4 0 0 0 11.6 3H4.4A1.4 1.4 0 0 0 3 4.4v7.2A1.4 1.4 0 0 0 4.4 13h.1" /></>,
  link: <><path d="M8.3 11.7a3.2 3.2 0 0 0 4.5 0l2.9-2.9a3.2 3.2 0 0 0-4.5-4.5l-.9.9" /><path d="M11.7 8.3a3.2 3.2 0 0 0-4.5 0l-2.9 2.9a3.2 3.2 0 0 0 4.5 4.5l.9-.9" /></>,
  download: <path d="M10 3v9.5M5.9 8.7 10 12.8l4.1-4.1M3.5 16.7h13" />,
  upload: <path d="M10 12.8V3.3M5.9 7.4 10 3.3l4.1 4.1M3.5 16.7h13" />,
  print: <><path d="M5.8 7.3V3h8.4v4.3M5.8 14H3.5V7.3h13V14h-2.3" /><path d="M5.8 11.8h8.4V17H5.8Z" /></>,
  filter: <path d="M3 5h14M5.8 10h8.4M8.3 15h3.4" />,
  layers: <path d="m10 3 7.2 3.7L10 10.4 2.8 6.7 10 3ZM3.6 10.2 10 13.5l6.4-3.3M3.6 13.5 10 16.8l6.4-3.3" />,
  locate: <><circle cx="10" cy="10" r="4.8" /><path d="M10 2v3.2M10 14.8V18M2 10h3.2M14.8 10H18" /></>,
  eye: <><path d="M1.9 10S4.7 4.7 10 4.7 18.1 10 18.1 10 15.3 15.3 10 15.3 1.9 10 1.9 10Z" /><circle cx="10" cy="10" r="2.3" /></>,
  eyeOff: <><path d="M7.9 5a7.6 7.6 0 0 1 2.1-.3c5.3 0 8.1 5.3 8.1 5.3a13.7 13.7 0 0 1-2 2.6M12 12.1A2.7 2.7 0 0 1 7.9 8.5M5.3 6.3A13.4 13.4 0 0 0 1.9 10s2.8 5.3 8.1 5.3a7.7 7.7 0 0 0 3.8-1M3 3l14 14" /></>,
  warn: <><path d="M10 3 2.2 16.5h15.6L10 3Z" /><path d="M10 8.2v3.7M10 14.1h.01" /></>,
  info: <><circle cx="10" cy="10" r="7.2" /><path d="M10 9.3v4.2M10 6.6h.01" /></>,
  clock: <><circle cx="10" cy="10" r="7.2" /><path d="M10 5.9V10l2.7 1.7" /></>,
  sun: <><circle cx="10" cy="10" r="3.3" /><path d="M10 1.9v1.8M10 16.3v1.8M4.3 4.3l1.2 1.2M14.5 14.5l1.2 1.2M1.9 10h1.8M16.3 10h1.8M4.3 15.7l1.2-1.2M14.5 5.5l1.2-1.2" /></>,
  moon: <path d="M16.8 12A7.2 7.2 0 0 1 8 3.2 7.2 7.2 0 1 0 16.8 12Z" />,
  out: <path d="M8 3.5H4v13h4M12.7 6.4 16.3 10l-3.6 3.6M16 10H7.8" />,
  signalOff: <><path d="M10 15.8h.01M7.2 12.9a4 4 0 0 1 5 -.4M4.5 10a7.7 7.7 0 0 1 4.2-2.1M12.3 8.2a7.7 7.7 0 0 1 3.2 1.8M2 7.2a11.5 11.5 0 0 1 3.8-2.3M9.5 4.1A11.5 11.5 0 0 1 18 7.2M3 2.5l14 15" /></>,
  building: <path d="M4 17.2V3.5h8v13.7M12 8h4v9.2M2.5 17.2h15M6.6 6.8h2.8M6.6 10h2.8M6.6 13.2h2.8" />,
  wallet: <><rect x="2.7" y="5" width="14.6" height="11" rx="1.7" /><path d="M2.7 8.3h14.6M13 12.3h1.6" /></>,
  device: <><rect x="5.5" y="2.3" width="9" height="15.4" rx="1.8" /><path d="M9 14.9h2" /></>,
  target: <><circle cx="10" cy="10" r="7.2" /><circle cx="10" cy="10" r="3" /></>,
  refresh: <path d="M16.5 8.3A6.8 6.8 0 0 0 4.3 6.2L3 7.6M3 3.8v3.8h3.8M3.5 11.7a6.8 6.8 0 0 0 12.2 2.1L17 12.4M17 16.2v-3.8h-3.8" />,
  undo: <path d="M7 4.2 3.2 8 7 11.8M3.6 8h8.2a4.4 4.4 0 0 1 0 8.8H8" />,
  lock: <><rect x="4.3" y="8.8" width="11.4" height="8" rx="1.6" /><path d="M6.9 8.8V6.4a3.1 3.1 0 0 1 6.2 0v2.4" /></>,
  sound: <path d="M3 7.8v4.4h2.9l3.9 3.3V4.5L5.9 7.8H3ZM12.8 7.6a3.4 3.4 0 0 1 0 4.8M15 5.4a6.5 6.5 0 0 1 0 9.2" />,
  mute: <path d="M3 7.8v4.4h2.9l3.9 3.3V4.5L5.9 7.8H3ZM13 8l4 4M17 8l-4 4" />,
  star: <path d="m10 2.9 2.2 4.5 5 .7-3.6 3.5.8 4.9L10 14.2l-4.4 2.3.8-4.9L2.8 8.1l5-.7L10 2.9Z" />,
} satisfies Record<string, ReactElement>;

export type IconKey = keyof typeof P;

/** `flip` mirrors direction-carrying icons (back, next, out) in Arabic. */
export function Ic({ n, size = 18, className = "", flip = false }: { n: IconKey; size?: number; className?: string; flip?: boolean }) {
  return (
    <svg width={size} height={size} viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.6} strokeLinecap="round" strokeLinejoin="round" aria-hidden className={`shrink-0 ${flip ? "rtl:-scale-x-100" : ""} ${className}`}>
      {P[n]}
    </svg>
  );
}

/** RouteMind's mark: a route between two stops. */
export function Mark({ size = 28, className = "" }: { size?: number; className?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden className={`shrink-0 ${className}`}>
      <rect width="32" height="32" rx="7" fill="#3AA76D" />
      <path d="M9.5 22.5h8.3a3.9 3.9 0 0 0 0-7.8h-3.6a3.9 3.9 0 0 1 0-7.8h8.3" transform="translate(0 1.3)" fill="none" stroke="#fff" strokeWidth="2.7" strokeLinecap="round" />
      <circle cx="9.2" cy="23.8" r="3.3" fill="#fff" />
      <circle cx="22.8" cy="8.2" r="3.3" fill="#fff" />
      <circle cx="9.2" cy="23.8" r="1.3" fill="#1C7449" />
      <circle cx="22.8" cy="8.2" r="1.3" fill="#1C7449" />
    </svg>
  );
}
