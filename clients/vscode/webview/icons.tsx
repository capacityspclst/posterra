// Small line icons, drawn to match VS Code's codicons at 16 px.

import type { ReactNode } from "react";
import type { SkillIcon } from "../src/protocol";

function Svg({ children, size = 16, title }: { children: ReactNode; size?: number; title?: string }) {
  return (
    <svg
      className="icon"
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.3"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden={title ? undefined : true}
      role={title ? "img" : undefined}
    >
      {title && <title>{title}</title>}
      {children}
    </svg>
  );
}

/** The panel's icons, drawn to match VS Code's. */
export const Icon = {
  file: () => (
    <Svg>
      <path d="M4 1.5h5l3 3v10H4z" />
      <path d="M9 1.5v3h3" />
    </Svg>
  ),
  folder: () => (
    <Svg>
      <path d="M1.5 3.5h4l1.5 1.5h7.5v8h-13z" />
    </Svg>
  ),
  search: () => (
    <Svg>
      <circle cx="6.5" cy="6.5" r="4" />
      <path d="M9.5 9.5l5 5" />
    </Svg>
  ),
  edit: () => (
    <Svg>
      <path d="M10.5 2.5l3 3-8 8H2.5v-3z" />
      <path d="M9 4l3 3" />
    </Svg>
  ),
  plus: () => (
    <Svg>
      <path d="M8 3v10M3 8h10" />
    </Svg>
  ),
  terminal: () => (
    <Svg>
      <rect x="1.5" y="2.5" width="13" height="11" rx="1" />
      <path d="M4 6l2.5 2L4 10M8 10.5h4" />
    </Svg>
  ),
  plug: () => (
    <Svg>
      <path d="M5.5 1.5v3M10.5 1.5v3M3.5 4.5h9v3a4.5 4.5 0 0 1-9 0zM8 12v2.5" />
    </Svg>
  ),
  check: () => (
    <Svg>
      <path d="M3 8.5l3 3 7-7" />
    </Svg>
  ),
  x: () => (
    <Svg>
      <path d="M4 4l8 8M12 4l-8 8" />
    </Svg>
  ),
  shield: () => (
    <Svg>
      <path d="M8 1.5l5.5 2v4c0 3.5-2.5 6-5.5 7-3-1-5.5-3.5-5.5-7v-4z" />
    </Svg>
  ),
  stop: () => (
    <Svg>
      <rect x="4" y="4" width="8" height="8" rx="1" fill="currentColor" stroke="none" />
    </Svg>
  ),
  send: () => (
    <Svg>
      <path d="M2 8l12-6-4.5 12L7.5 9z" />
      <path d="M7.5 9L14 2" />
    </Svg>
  ),
  back: () => (
    <Svg>
      <path d="M10 3L5 8l5 5" />
    </Svg>
  ),
  trash: () => (
    <Svg>
      <path d="M2.5 4h11M6 4V2.5h4V4M4 4l.7 9.5h6.6L12 4" />
    </Svg>
  ),
  undo: () => (
    <Svg>
      <path d="M4 7h6.5a3 3 0 0 1 0 6H7" />
      <path d="M6.5 4.5L4 7l2.5 2.5" />
    </Svg>
  ),
  chevron: ({ open }: { open: boolean }) => (
    <Svg size={12}>
      <path d={open ? "M3.5 6l4.5 4.5L12.5 6" : "M6 3.5L10.5 8 6 12.5"} />
    </Svg>
  ),
  spark: () => (
    <Svg>
      <path d="M8 1.5v3M8 11.5v3M1.5 8h3M11.5 8h3M3.5 3.5l2 2M10.5 10.5l2 2M12.5 3.5l-2 2M5.5 10.5l-2 2" />
    </Svg>
  ),
  warn: () => (
    <Svg>
      <path d="M8 1.8l6.5 12H1.5z" />
      <path d="M8 6.5v3.2M8 11.6v.1" />
    </Svg>
  ),
  lock: () => (
    <Svg>
      <rect x="3" y="7" width="10" height="7" rx="1" />
      <path d="M5 7V5a3 3 0 0 1 6 0v2" />
    </Svg>
  ),
  diff: () => (
    <Svg>
      <rect x="1.5" y="2.5" width="5.5" height="11" rx="1" />
      <rect x="9" y="2.5" width="5.5" height="11" rx="1" />
      <path d="M3 6h2.5M10.5 6h2.5M11.75 4.75v2.5M3 10h2.5M10.5 10h2.5" />
    </Svg>
  ),
  book: () => (
    <Svg>
      <path d="M8 4c-1.6-1.2-3.8-1.5-6.5-1v10c2.7-.5 4.9-.2 6.5 1 1.6-1.2 3.8-1.5 6.5-1V3c-2.7-.5-4.9-.2-6.5 1z" />
      <path d="M8 4v10" />
    </Svg>
  ),
  beaker: () => (
    <Svg>
      <path d="M6 1.5h4M6.5 1.5v4.5L2.5 13a1 1 0 0 0 .9 1.5h9.2a1 1 0 0 0 .9-1.5L9.5 6V1.5" />
      <path d="M4.3 10h7.4" />
    </Svg>
  ),
  wrench: () => (
    <Svg>
      <path d="M10.5 1.8a3.5 3.5 0 0 0-3.2 4.8L2 11.9a1.5 1.5 0 0 0 2.1 2.1l5.3-5.3a3.5 3.5 0 0 0 4.8-3.2l-2 2-2-.5-.5-2z" />
    </Svg>
  ),
  eye: () => (
    <Svg>
      <path d="M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8z" />
      <circle cx="8" cy="8" r="2" />
    </Svg>
  ),
  commit: () => (
    <Svg>
      <circle cx="8" cy="8" r="2.5" />
      <path d="M1.5 8h4M10.5 8h4" />
    </Svg>
  ),
  level: () => (
    <Svg>
      <path d="M2.5 13.5v-3M6.5 13.5v-6M10.5 13.5v-9M14 13.5H1.5" />
    </Svg>
  ),
};

/** The icon for a skill card. */
export function skillIcon(icon: SkillIcon) {
  switch (icon) {
    case "book":
      return Icon.book();
    case "search":
      return Icon.search();
    case "beaker":
      return Icon.beaker();
    case "wrench":
      return Icon.wrench();
    case "plus":
      return Icon.plus();
    case "eye":
      return Icon.eye();
    case "commit":
      return Icon.commit();
    default:
      return Icon.spark();
  }
}

/** The icon for a tool call. */
export function toolIcon(tool: string) {
  if (tool === "read_file") return Icon.file();
  if (tool === "list_files") return Icon.folder();
  if (tool === "search_files") return Icon.search();
  if (tool === "write_to_file") return Icon.plus();
  if (tool === "replace_in_file") return Icon.edit();
  if (tool === "execute_command") return Icon.terminal();
  return Icon.plug();
}

/** The Posterra mark, drawn in the theme's colors so it reads on dark backgrounds too. */
export function Mark({ size = 18 }: { size?: number }) {
  const dot = (cx: number, cy: number, o: number) => <circle key={`${cx}-${cy}`} cx={cx} cy={cy} r="3.6" fill="currentColor" opacity={o} />;
  return (
    <svg className="mark" width={size} height={size} viewBox="0 0 40 40" aria-hidden="true">
      {dot(8, 8, 0.4)}
      {dot(8, 20, 0.55)}
      {dot(8, 32, 0.7)}
      {dot(20, 8, 0.55)}
      {dot(20, 20, 0.7)}
      {dot(20, 32, 0.85)}
      {dot(32, 8, 0.7)}
      {dot(32, 20, 0.85)}
      <path d="M8 8L28.5 28.5" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" opacity="0.55" />
      <circle cx="32" cy="32" r="7" fill="#D4931C" />
    </svg>
  );
}
