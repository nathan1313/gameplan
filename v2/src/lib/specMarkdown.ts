/**
 * specMarkdown — parse and emit openspec spec files
 * (`specs/<cap>/spec.md`).
 *
 * Schema (per openspec/spec-driven):
 *
 *   ## ADDED Requirements
 *
 *   ### Requirement: <name>
 *   <body>
 *
 *   #### Scenario: <name>
 *   - **WHEN** <condition>
 *   - **THEN** <expected>
 *
 *   ## MODIFIED Requirements
 *   ## REMOVED Requirements
 *   (same shape)
 *
 * Only canonical sections are recognized. Anything else (intro prose,
 * stray headings) is dropped on emit. The wizard's job is to render
 * the schema, not preserve arbitrary prose.
 */

export interface SpecScenario {
  name: string;
  when: string;
  then: string;
}

export interface SpecRequirement {
  name: string;
  body: string;
  scenarios: SpecScenario[];
}

export type SpecSectionKind = "ADDED" | "MODIFIED" | "REMOVED";

export interface SpecSection {
  kind: SpecSectionKind;
  requirements: SpecRequirement[];
}

export interface ParsedSpec {
  /** Free-form markdown before the first ADDED/MODIFIED/REMOVED section (e.g. "## Purpose"). Preserved verbatim on emit. */
  preamble: string;
  sections: SpecSection[];
}

/** Split a markdown body into lines preserving trailing newlines. */
function lines(text: string): string[] {
  // Drop a single trailing newline so we don't double-up on emit,
  // but keep interior blank lines.
  const t = text.endsWith("\n") ? text.slice(0, -1) : text;
  return t.split("\n");
}

/** Trim a single trailing newline off the body content. */
function trim(s: string): string {
  return s.replace(/^\n+|\n+$/g, "");
}

/**
 * Parse a spec markdown document into sections and requirements.
 * Sections appear in source order; within each section, requirements
 * appear in source order; scenarios within each requirement appear
 * in source order.
 */
export function parseSpecMarkdown(text: string): ParsedSpec {
  const result: ParsedSpec = { preamble: "", sections: [] };
  const allLines = lines(text);

  let currentSection: SpecSection | null = null;
  let currentReq: SpecRequirement | null = null;
  let currentScenario: SpecScenario | null = null;
  // Body buffer accumulates between structured lines until we hit
  // the next heading. Each heading consumes the buffer and resets.
  let bodyBuf: string[] = [];
  // Preamble buffer captures everything before the first ADDED/
  // MODIFIED/REMOVED heading so we can round-trip it on emit.
  let preambleBuf: string[] = [];

  const flushScenario = () => {
    if (currentScenario && currentReq) {
      currentReq.scenarios.push(currentScenario);
      currentScenario = null;
    }
  };
  const flushReq = () => {
    flushScenario();
    if (currentReq && currentSection) {
      currentReq.body = trim(bodyBuf.join("\n"));
      bodyBuf = [];
      currentSection.requirements.push(currentReq);
      currentReq = null;
    }
  };
  const flushSection = () => {
    flushReq();
    if (currentSection) {
      result.sections.push(currentSection);
      currentSection = null;
    }
  };

  for (const line of allLines) {
    const sectionMatch = /^## (ADDED|MODIFIED|REMOVED) Requirements\s*$/.exec(
      line,
    );
    if (sectionMatch) {
      // First section hit: anything accumulated so far is preamble.
      if (result.sections.length === 0 && !currentSection) {
        result.preamble = trim(preambleBuf.join("\n"));
        preambleBuf = [];
      }
      flushSection();
      currentSection = {
        kind: sectionMatch[1] as SpecSectionKind,
        requirements: [],
      };
      continue;
    }
    const reqMatch = /^### Requirement: (.+?)\s*$/.exec(line);
    if (reqMatch) {
      flushReq();
      currentReq = {
        name: reqMatch[1],
        body: "",
        scenarios: [],
      };
      continue;
    }
    const scenMatch = /^#### Scenario: (.+?)\s*$/.exec(line);
    if (scenMatch) {
      flushScenario();
      currentScenario = { name: scenMatch[1], when: "", then: "" };
      continue;
    }
    if (currentScenario) {
      const whenM = /^- \*\*WHEN\*\*\s+(.+)$/.exec(line);
      if (whenM) {
        currentScenario.when = whenM[1];
        continue;
      }
      const thenM = /^- \*\*THEN\*\*\s+(.+)$/.exec(line);
      if (thenM) {
        currentScenario.then = thenM[1];
        continue;
      }
    }
    // Otherwise: accumulate into body buf (or preamble buf if no
    // section active yet).
    if (currentSection) {
      bodyBuf.push(line);
    } else {
      preambleBuf.push(line);
    }
  }
  // If no ADDED/MODIFIED/REMOVED section was found, the whole file
  // is preamble — preserve it so the editor doesn't blank the file.
  if (result.sections.length === 0 && !currentSection) {
    result.preamble = trim(preambleBuf.join("\n"));
    preambleBuf = [];
  }
  flushSection();

  return result;
}

/** Emit a ParsedSpec back to canonical markdown. */
export function emitSpecMarkdown(parsed: ParsedSpec): string {
  const parts: string[] = [];
  // Re-emit the preamble verbatim so intro prose (e.g. "## Purpose")
  // survives the round-trip.
  if (parsed.preamble) {
    parts.push(parsed.preamble);
    parts.push("");
  }
  for (const section of parsed.sections) {
    if (section.requirements.length === 0) continue;
    parts.push(`## ${section.kind} Requirements`);
    parts.push("");
    for (const req of section.requirements) {
      parts.push(`### Requirement: ${req.name}`);
      if (req.body) {
        parts.push("");
        parts.push(req.body);
        parts.push("");
      }
      for (const scen of req.scenarios) {
        parts.push(`#### Scenario: ${scen.name}`);
        parts.push(`- **WHEN** ${scen.when}`);
        parts.push(`- **THEN** ${scen.then}`);
        parts.push("");
      }
    }
  }
  // Trim trailing blank lines so we don't pile up on every save.
  while (parts.length > 0 && parts[parts.length - 1] === "") {
    parts.pop();
  }
  return parts.join("\n") + "\n";
}
