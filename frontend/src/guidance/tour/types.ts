/** One popover. */
export type Step = {
  /** `data-tour` value of the element to point at; none = centred popover */
  anchor?: string;
  title: string;
  body: string;
  side?: 'top' | 'right' | 'bottom' | 'left';
  align?: 'start' | 'center' | 'end';
  /** Leave the step out when its anchor isn't on the page (instead of centring it), e.g. an empty list */
  optional?: boolean;
};

/** The steps shown on one page */
export type Segment = {
  /** Where the tour goes for this segment */
  url: () => string | Promise<string>;
  match: (path: string) => boolean;
  steps: Step[];
};

export type Chapter = {
  id: string;
  title: string;
  summary: string;
  /** Raise when the chapter changes enough to show it again: the Help link then marks it as updated */
  version: number;
  segments: Segment[];
};

/** The tour in progress. `full` walks every chapter, `single` just one. */
export type Run = { mode: 'full' | 'single'; chapter: string; segment: number; step: number };
