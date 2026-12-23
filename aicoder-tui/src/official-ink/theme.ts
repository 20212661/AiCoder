/**
 * The palette: the terminal's own colours, one warm accent, greys.
 *
 * Everything that draws reads from here, so the look changes in one place.
 * The accent is the terracotta Claude Code uses; chalk downgrades it to the
 * nearest colour a terminal supports, so a hex value is safe everywhere.
 * Status colours (green / red / yellow) stay: they carry meaning.
 */
export const theme = {
  colors: {
    /** The one saturated colour: the input box, the prompt, headings. */
    primary: "#d97757",
    accent: "#d97757",
    /** What something is: the run's step, a tool call's arguments. */
    secondary: "gray",
    success: "green",
    error: "red",
    warning: "yellow",
    info: "blueBright",
    /** Modes: act is the default and takes the accent; the read-only ones are cool. */
    plan: "cyan",
    act: "#d97757",
    sniff: "blue",
    user: "gray",
    assistant: "white",
    tool: "white",
    dim: "gray",
  },
} as const;

export type ThemeColor = (typeof theme.colors)[keyof typeof theme.colors];
