import type {
  Config,
  FailedCard,
  Filters,
  HistoryEntry,
  PendingJob,
  Preset,
  RefItem,
  Stats,
} from "./types.js";

export const state = {
  config: null as Config | null,
  mode: "image" as "image" | "video",
  entries: [] as HistoryEntry[],
  selected: new Set<number>(),
  refs: [] as RefItem[],
  logs: [] as string[],
  failed: [] as FailedCard[],
  pending: [] as PendingJob[],
  pollTimer: null as number | null,
  detailId: null as number | null,
  themeMenu: null as HTMLElement | null,
  modelMenu: null as HTMLElement | null,
  failedDetail: null as FailedCard | null,
  filters: { query: "", model: "", favoritesOnly: false } as Filters,
  stats: null as Stats | null,
  presets: [] as Preset[],
};
