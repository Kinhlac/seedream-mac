export interface ResOption {
  title: string;
  value: string;
}

export interface ModelDef {
  id: string;
  label: string;
  resolutions: string[];
  aspect_ratios: string[];
  max_count: number;
  max_references: number;
  seed: boolean;
}

export interface VideoModelDef {
  id: string;
  label: string;
  durations: number[];
  resolutions: string[];
  aspect_ratios: string[];
  frame_images: string[];
  audio: boolean;
  seed: boolean;
}

export interface Config {
  api_key_set: boolean;
  out_dir: string;
  model: string;
  models: ModelDef[];
  resolution: string;
  aspect_ratio: string;
  count: number;
  seed: number;
  prompt: string;
  theme: string;
  aspect_ratios: string[];
  res_options: ResOption[];
  max_references: number;
  mode: string;
  video_model: string;
  video_models: VideoModelDef[];
  video_duration: number;
  video_resolution: string;
  video_aspect_ratio: string;
  video_audio: boolean;
  upscale_tone_match: boolean;
  max_video_references: number;
}

export interface RefItem {
  url: string;
  name: string;
}

export interface HistoryEntry {
  id: number;
  kind?: string;
  path: string;
  media: string;
  prompt: string;
  time: string;
  aspect_ratio?: string | null;
  resolution?: string | null;
  seed?: number | null;
  refs?: RefItem[];
  cost?: number;
  elapsed?: number;
  model?: string;
  duration?: number | null;
  audio?: boolean;
  upscale?: boolean;
  upscaled_from?: number | null;
  source_size?: [number, number] | null;
  output_size?: [number, number] | null;
  tone_match?: boolean;
  upscale_prompt_version?: number;
  favorite?: boolean;
  job?: string;
}

export interface Meta {
  aspect_ratio?: string | null;
  resolution?: string | null;
  seed?: number | null;
  refs: RefItem[];
  cost: number;
  elapsed: number;
  model: string;
  duration?: number | null;
  audio?: boolean;
  upscale?: boolean;
  upscaled_from?: number | null;
  output_size?: [number, number] | null;
}

export interface UpscaleJob {
  id: string;
  model: string;
  aspect_ratio: string | null;
  resolution: string;
}

export interface RunningJob {
  id: string;
  kind: "image" | "video";
  label: string;
  status: string;
  created: number;
  can_stop: boolean;
  upscale: boolean;
}

export interface JobPoll extends Partial<RunningJob> {
  status: string;
  log: string[];
  images: HistoryEntry[];
  meta: Meta | null;
  error: string | null;
}

export interface FailedCard {
  id: number;
  kind: "image" | "video";
  message: string;
  prompt: string;
  time: string;
}

export interface SpendBucket {
  cost: number;
  count: number;
}

export interface Stats {
  totals: { today: SpendBucket; month: SpendBucket; all: SpendBucket };
  by_model: Array<{ model: string; kind: string; cost: number; count: number }>;
  estimates: Record<string, { avg: number; samples: number }>;
}

export interface Preset {
  id: string;
  name: string;
  prompt: string;
}

export interface Filters {
  query: string;
  model: string;
  favoritesOnly: boolean;
}

export interface PendingJob {
  jobId: string;
  kind: "image" | "video";
  placeholder: HTMLElement;
  prompt: string;
}

export interface ThemeDef {
  id: string;
  label: string;
  swatches: string[];
}
