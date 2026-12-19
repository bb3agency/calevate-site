import type { VoiceLine, VoiceLineGroup, VoiceLines } from "@/lib/api/voiceLines";

function row(
  line: VoiceLineGroup["line"],
  language: string,
  name: string,
  source: VoiceLine["source"],
  offered = true,
): VoiceLine {
  return {
    language,
    language_name: name,
    said: source === "platform" ? "" : source === "missing" ? "Please say that again." : `${name} words for ${line}.`,
    source,
    draft: null,
    offered,
    waiting: offered && (source === "draft" || source === "missing"),
    changed_at: source === "written" ? "2026-12-03T05:00:00Z" : null,
    decided: null,
    confirmation: `change_voice_line:${line}:${language}`,
  };
}

/** Lines callers hear (D-1119): a line of each source. English stands in for every language; the
 *  real lines are the founder's. */
export const VOICE_LINES: VoiceLines = {
  waiting: 2,
  max_chars: 200,
  lines: [
    {
      line: "on_the_line",
      said_by: "agents",
      use: "The caller has gone quiet.",
      languages: [
        row("on_the_line", "te-IN", "Telugu", "shipped"),
        { ...row("on_the_line", "hi-IN", "Hindi", "platform"), draft: "A machine's words." },
      ],
    },
    {
      line: "say_again",
      said_by: "loop",
      use: "Asks the caller to repeat, so the agent can try again.",
      languages: [
        row("say_again", "te-IN", "Telugu", "draft"),
        row("say_again", "hi-IN", "Hindi", "missing"),
        row("say_again", "en-IN", "English", "shipped"),
        row("say_again", "ta-IN", "Tamil", "missing", false),
      ],
    },
    {
      line: "trouble",
      said_by: "loop",
      use: "The call cannot go on. Said last, then the line is closed.",
      languages: [
        row("trouble", "te-IN", "Telugu", "written"),
        row("trouble", "en-IN", "English", "shipped"),
      ],
    },
  ],
};
