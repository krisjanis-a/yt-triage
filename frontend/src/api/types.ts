// Response shapes of the FastAPI JSON API (yttriage/api/).

export type Verdict = 'watch' | 'summary' | 'skip';
export type Status = 'new' | 'hidden';
export type JobState = 'running' | 'done' | 'error' | 'warning';

export interface Job {
  key: string;
  label: string;
  state: JobState;
  progress: string;
  error: string | null;
  summary?: string;
  started: number;
  finished: number | null;
  output?: number;
  output_title?: string;
}

export interface AppState {
  jobs: Job[];
  ai_on: boolean;
  ai_forced: boolean;
  counts: { verdicts: Partial<Record<Verdict | 'untriaged', number>> };
  opened_below_pct: number;  // a watched percent under this shows as "Opened"; 0 = off
}

export interface Source {
  id: string;
  title: string;
  item_count: number | null;
}

/** who decided "listenable": your own toggle, the channel default, or the AI's guess */
export type ListenBy = 'you' | 'channel' | 'ai';

export interface VideoRow {
  id: string;
  title: string | null;
  channel_id: string | null;
  channel_title: string | null;
  published_at: string | null;
  duration_s: number | null;
  verdict: Verdict | null;
  score: number | null;
  reason: string | null;
  topics: string[];
  status: Status;
  user_rating: number | null;
  watched_at: string | null;
  /** how much of it you watched, 1-100; null = unknown (watch time assumes a default) */
  watched_pct: number | null;
  /** fine as audio only: 1 yes, 0 needs the screen, null unknown; listen_by says who decided it */
  listen: number | null;
  listen_by: ListenBy | null;
  has_summary: boolean;
  channel_thumb: string;
  sources: string[];
}

export interface VideoList {
  rows: VideoRow[];
  total: number;
  hours: number;
  offset: number;
  more: boolean;
}

export interface Link {
  url: string;
  host: string;
  label: string;
  category: string;
}

export interface VideoDetail {
  video: VideoRow & {
    description: string | null;
    notes: string | null;
    triaged_by: string | null;
    view_count: number | null;
    tags: string[];
  };
  channel_thumb: string;
  channel_rating: number | null;
  channel_note: string;
  channel_listen: boolean | null;
  links: Link[];
  chapters: { ts: string; title: string }[];
  comments: { author: string; likes: number; text: string }[];
  summary: { html: string; model: string; created_at: string } | null;
  sources: string[];
  transcript: { language: string | null; is_generated: number | null; error: string | null; ok: number } | null;
}

export interface ChannelRow {
  id: string;
  title: string | null;
  thumb: string | null;
  origin: string | null;
  last_polled: string | null;
  last_error: string | null;
  rating: number | null;
  note: string | null;
  n: number;
  n_watch: number;
  n_summary: number;
  n_skip: number;
  n_wl: number;
}

export interface ChannelDetail {
  id: string;
  followed: boolean;
  title: string;
  thumb: string;
  origin: string | null;
  last_polled: string | null;
  last_error: string | null;
  rating: number | null;
  note: string;
  /** default "listenable" for this channel's videos; null = none (each video's AI guess) */
  listenable: boolean | null;
  n: number;
  n_watched: number;
  n_watch: number;
  n_summary: number;
  n_skip: number;
  n_rated: number;
  avg_rating: number | null;
  n_wl: number;
}

export interface GoogleStatus {
  configured: boolean;
  connected: boolean;
  channel_title: string;
  error: string;
  redirect_uri: string;
}

export interface ChannelsData {
  rows: ChannelRow[];
  google: GoogleStatus;
  last_sync: { started: string; ok: number | null; error: string | null } | null;
  max_age_days: number;
  sync_hours: number;
}

export interface PlaylistRow {
  id: string;
  title: string;
  url: string;
  item_count: number | null;
  imported_at: string | null;
  untriaged: number;
  cover: string | null;
  n_watch: number;
  secs: number;
}

export interface PlaylistsData {
  rows: PlaylistRow[];
  has_cookies: boolean;
  cookies_file: string;
}

/** A playlist in your YouTube library (playlist browser). */
export interface LibraryPlaylist {
  id: string;
  title: string;
  thumb: string;
  count: number | null;
  kind: 'watch_later' | 'liked' | 'own' | 'saved';
  privacy: string;
  owner: string;
}

export interface HistoryRow {
  video_id: string;
  title: string | null;
  channel_id: string | null;
  channel_title: string | null;
  at: string | null;
  exact: boolean;
  times: number;
  tracked: boolean;
  verdict: Verdict | null;
  score: number | null;
  user_rating: number | null;
  watched_pct: number | null;
  /** YouTube's own progress bar (0-100) from the last history sync; null = not seen. Your watched_pct wins. */
  yt_pct: number | null;
  duration_s: number | null;
  available: number | null;
}

export type AssumeMode = 'full' | 'config' | 'average' | 'median';
/** what watches without a known percent count as: the app setting, the percent in effect, config.toml's value and
 *  how many known percents average/median were taken over */
export interface AssumeInfo { mode: AssumeMode; pct: number; config_pct: number; n: number }

export interface WatchTotals {
  s: number;
  entries: number;
  known: number;
  no_length: number;
  assumed_pct: number;
  assume: AssumeInfo;
  /** one watch counts at most this many seconds (live streams report years) */
  max_s: number;
}

export interface HistoryFilters {
  q: string;
  channel: string;
  start: string;
  end: string;
  length: string[];
}

export type HistoryDay = { day: string; rows: HistoryRow[] };

/** A later page of the history list (rows_only): just the rows. */
export interface HistoryRows {
  days: HistoryDay[];
  total: number;
  offset: number;
  more: boolean;
}

export interface HistoryData extends HistoryRows {
  order: 'relevance' | 'newest' | 'oldest';
  mode: 'text' | 'meaning';
  fuzzy: boolean;
  note: string;
  meaning_k: number;
  filters: HistoryFilters;
  channel_title: string;
  timeline: { m: string; y: number; mo: number; n: number; h: number; sel: boolean }[];
  years: { y: number; months: number; n: number; h: number }[];
  peak: number;
  peak_h: number;
  /** estimated watch time of everything listed: s seconds over `entries` watches, `known` of them with a real % (yours or YouTube's),
   *  `no_length` without a known length (not counted) */
  watch: WatchTotals;
  top: { channel_id: string; title: string; n: number }[];
  stats: { entries: number; videos: number; first: string | null; last: string | null };
  cover: { videos: number; looked_up: number; unavailable: number; embedded: number };
  has_cookies: boolean;
  has_key: boolean;
  cookies_file: string;
  /** daily Google export (Data Portability API) */
  export: HistoryExport;
}

export interface HistoryExport {
  configured: boolean;
  connected: boolean;
  error: string;
  /** end of the last imported export window (UTC ISO), '' before the first */
  last_end: string;
  last_import: { at?: string; watches?: number; new?: number };
  /** start time of the export Google is building now, '' if none */
  pending_since: string;
  every_hours: number;
  /** when Google access runs out, assuming 180 days (UTC ISO; '' when not connected) */
  ends_at: string;
  ends_soon: boolean;
}

export interface AppField {
  name: string;
  label: string;
  kind: 'text' | 'textarea' | 'playlist' | 'select' | 'checkbox';
  options: string[];
  default: string;
  help: string;
}

export interface MiniApp {
  name: string;
  title: string;
  description: string;
  icon: string;
  href: string;
  uses_llm: boolean;
  fields: AppField[];
  outputs: number;
}

export interface OutputRow {
  id: number;
  app: string;
  app_title: string;
  title: string;
  created_at: string;
}

export interface Output extends OutputRow {
  markdown: string;
  html: string;
}

export interface CurateFilters {
  kw: string;
  topic: string;
  similar: string;
  verdict: string;
  channel: string;
  cid: string;
  kw_desc: boolean;
  unavailable: boolean;
  dups: boolean;
  similar_n: number;
  rmin: number | null;
  rmax: number | null;
  older: number | null;
  longer: number | null;
  shorter: number | null;
  run: number | null;
}

export interface CurateRow {
  id: string;
  title: string | null;
  channel_id: string | null;
  channel_title: string | null;
  duration_s: number | null;
  published_at: string | null;
  verdict: Verdict | null;
  score: number | null;
  reason: string | null;
  topics: string[];
  position: number | null;
  rating: number | null;
  why: string[];
  pending: [string, string][];
  dup_group?: string[];
}

export interface CurateSummary {
  wl_total: number;
  wl_gone: number;
  pending: number;
  approved: number;
  applying: boolean;
  overview: {
    verdicts: Partial<Record<Verdict | 'untriaged', { n: number; hours: number }>>;
    dups: number;
    channels: { channel_id: string; title: string; n: number; hours: number }[];
    hours: number;
  };
  runs: { id: number; prompt: string; candidates: number; matched: number; created_at: string }[];
  targets: string[];
  topics: { topic: string; n: number }[];
  actions: Record<string, string>;
  labels: Record<string, string>;
  purgatory: string;
}

export interface CurateResults {
  filters: CurateFilters;
  filtered: boolean;
  rows: CurateRow[];
  note: string;
  cid_title: string;
  hours: number;
}

export interface PendingChange {
  id: number;
  video_id: string;
  action: string;
  target_id: string | null;
  target_title: string | null;
  status: 'proposed' | 'approved' | 'failed' | 'done' | 'undone';
  reason: string | null;
  error: string | null;
  proposed_by: string;
  created_at: string;
  decided_at: string | null;
  title: string | null;
  channel_title: string | null;
  duration_s: number | null;
  can_undo?: boolean;
}

export interface SettingsData {
  profile: string;
  profile_suggestions: number;
  has_api_key: boolean;
  has_cookies: boolean;
  cookies_file: string;
  llm: { provider: string; triage_model: string; triage_effort: string; summary_model: string };
  poll_interval_minutes: number;
  auto_triage: boolean;
  runs: RunRow[];
  overview: SettingsOverview;
  config_overrides: number;  // how many config.toml values the app overrides
}

/** One config.toml key the app can override (Settings → Configuration). */
export interface ConfigField {
  key: string;  // "section.key"
  label: string;
  help?: string;
  unit?: string;
  type: 'int' | 'float' | 'bool' | 'str' | 'choice' | 'list';
  options?: string[];
  min?: number;
  max?: number;
  optional?: boolean;
  only?: string | string[];  // used only with this provider or these providers (e.g. 'anthropic')
  value: ConfigValue;  // in effect
  file_value: ConfigValue;  // config.toml (or the built-in default)
  overridden: boolean;
}
export type ConfigValue = string | number | boolean | string[];
export interface ConfigData {
  groups: { title: string; fields: ConfigField[] }[];
  file: string;
}

/** Cost hint for a model: tier from the output price per million tokens, or guessed from the name. */
export interface ModelCost {
  tier: 'low' | 'mid' | 'high' | 'free';
  price: [number, number] | null;  // USD per million tokens: input, output
  source: 'config' | 'list' | 'guess' | 'local';
}
export interface LlmModel { id: string; label: string; cost: ModelCost }
export interface LlmProvider {
  id: string;  // anthropic | openai | ollama | custom
  label: string;
  available: boolean;
  reason: string | null;  // why it can't be used
  models: LlmModel[];
  models_error: string | null;
  suggested: Record<string, string>;  // config key -> model, when switching to it
}
export interface LlmData { current: string; providers: LlmProvider[] }

export type ProfileBucket = 'watch' | 'summary' | 'skip';

/** An AI-proposed profile edit (Settings → Interest profile). Applied to the draft by the user, never automatically. */
export interface ProfileSuggestion {
  id: string;
  kind: 'add' | 'move' | 'remove' | 'about' | 'question';
  bucket: ProfileBucket | 'about' | '';
  rule: string;
  existing: string;
  from?: ProfileBucket;
  question: string;
  options: { label: string; bucket: ProfileBucket | ''; rule: string }[];
  why: string;
}

export interface ProfileSuggestions {
  generated_at: string | null;
  items: ProfileSuggestion[];
  evidence: Record<string, number>;
}

export interface AgreementStats {
  rated: number;
  agree: number;
  big_miss: number;
}

/** What the AI learned about you (taste.py): summary, whether your data changed since, agreement with your ratings. */
export interface LearnedProfile {
  text: string;
  html: string;
  generated_at: string | null;
  model: string;
  evidence: Record<string, number>;
  enabled: boolean;
  stale: boolean;
  agreement: { all: AgreementStats; last_30_days: AgreementStats };
}

export interface RunRow {
  id: number;
  kind: string;
  started: string;
  finished: string | null;
  ok: number | null;
  error: string | null;
  detail: string | null;
}

export interface SettingsOverview {
  videos: number;
  open: Partial<Record<Verdict | 'untriaged', number>>;
  triaged_by: Record<string, number>;
  channels: number;
  rated_channels: number;
  playlists: number;
  summaries: number;
  transcripts: number;
  history: number;
  history_7d: number;
  watch: { h7: number; h30: number; known_30d: number; entries_30d: number; assumed_pct: number; assume: AssumeInfo };
  changes_done: number;
  changes_open: number;
  ai: { d30: UsageTotal; today: UsageTotal; all: UsageTotal };
  daily: { day: string; viewed: number; hours: number; triaged: number; cost: number }[];
  last_runs: RunRow[];
  failed_24h: number;
}

export interface UsageTokens {
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  reasoning_tokens: number;
}

export interface UsageTotal extends UsageTokens {
  calls: number;
  errors: number;
  cost: number;
  unpriced_calls: number;
}

export interface UsageStats {
  days: number;
  totals: { today: UsageTotal; d7: UsageTotal; d30: UsageTotal; all: UsageTotal };
  breakdown: (UsageTokens & {
    feature: string; provider: string; model: string; calls: number; errors: number; avg_ms: number; cost: number | null;
  })[];
  daily: (UsageTotal & { day: string })[];
  unpriced_models: string[];
  filters: { features: string[]; models: string[]; triggers: string[] };
  storage: {
    calls: number; calls_with_text: number; text_mb: number; text_raw_mb: number; keep_text_days: number; max_text_mb: number;
  };
}

export interface UsageCall extends UsageTokens {
  id: number;
  created_at: string;
  duration_ms: number;
  feature: string;
  ref: string;
  trigger: string;
  job: string;
  provider: string;
  model: string;
  status: 'ok' | 'error';
  error: string | null;
  cost: number | null;
  has_text: boolean;
}

export interface UsageCallDetail extends UsageCall {
  params: Record<string, unknown>;
  price: Record<string, number> | null;
  parts: { role: string; content: unknown; size: number }[];
}

export interface ChatToolCall {
  name: string;
  input: Record<string, unknown>;
}

export interface ChatSession {
  id: number;
  title: string;
  updated_at: string;
  running: boolean;
}

export interface ChatPrompt {
  title: string;
  prompt: string;
  icon: 'watch' | 'summary' | 'plan' | 'search' | 'cleanup' | 'history';
}

export interface ChatPrompts {
  prompts: ChatPrompt[];
  generated_at: string | null;
  source: 'ai' | 'library';  // library: built from the library without a model call
  refresh?: boolean;          // the page should ask for new AI-made ones
}

export interface ChatMessage {
  id: number;
  role: 'user' | 'assistant';
  content: string;
  html: string;
  tools: ChatToolCall[];
  model: string;  // assistant: the model (and effort) that answered, e.g. "claude-opus-5-5 · high"; '' before this was kept
}

export interface ChatDetail {
  id: number;
  title: string;
  updated_at: string;
  model: string;   // the chat window's choice for the next reply; '' = the configured chat model
  effort: string;  // '' = the configured chat effort
  messages: ChatMessage[];
  running: { elapsed: number; tools: ChatToolCall[]; html: string } | null;  // html: the reply streamed so far
}

/** GET /api/chats/options: what the chat window's model and effort pickers offer. */
export interface ChatOptions {
  provider: string;
  default_model: string;
  default_effort: string;
  efforts: string[];  // empty: the provider takes no effort setting
  models: { id: string; label: string; tier: 'low' | 'mid' | 'high' | 'free' }[];
  models_error: string | null;
}

export interface HomeTotals { videos: number; hours: number; channels: number; new_channels?: number }
export interface HomeFact { id: string; text: string; to: string | null }
export interface HomePicks { key: string; title: string; hint: string; to: string; rows: VideoRow[] }
export interface HomeData {
  period: 'week' | 'month';
  days: number;
  start: string;
  end: string;
  totals: HomeTotals & { new_channels: number };
  prev: HomeTotals;
  daily: { d: string; n: number; h: number }[];
  top_channels: { id: string; title: string; n: number }[];
  library: { watch: number; watch_h: number; summary: number; untriaged: number; arrived: number };
  facts: HomeFact[];
  habits: HomeHabit[];
  picks: HomePicks[];
}

/** One viewing-habit signal against the period before: good (green), same (yellow), bad (red), none (no trend). */
export interface HomeHabit {
  id: string;
  label: string;
  value: string;
  before: string | null;
  trend: 'good' | 'same' | 'bad' | 'none';
  tip: string;
}
