/**
 * Smoke tests for the #158 full light-mode re-skin.
 *
 * Verifies two things:
 *   1. index.css defines BOTH a dark (default) palette and an
 *      html.light palette override.
 *   2. Components were migrated from slate-* to semantic tokens.
 */
import { describe, expect, it } from "vitest";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

const V2_SRC = join(__dirname, "..");
const STATUS_COLOR_RE = /\b(bg|text|border|ring)-(green|red|yellow|blue|orange|sky|emerald)-/;
// Slate-400/500/600 are status colors (used in pills/badges for
// visual hierarchy, not chrome). Chrome uses slate-700/800/900/950;
// the migration maps those to semantic tokens. Status uses keep
// raw colors because they need to stay semantically distinct.
const CHROME_SLATE_RE = /\b(?:bg|text|border|hover:bg|hover:text|placeholder)-slate-(?:700|800|900|950)\b/g;

function walk(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const p = join(dir, entry);
    const st = statSync(p);
    if (st.isDirectory()) {
      if (entry === "node_modules" || entry === "dist") continue;
      out.push(...walk(p));
    } else if (p.endsWith(".tsx")) {
      out.push(p);
    }
  }
  return out;
}

describe("light-mode re-skin (#158)", () => {
  it("index.css has an html.light palette override", () => {
    const css = readFileSync(join(V2_SRC, "index.css"), "utf8");
    expect(css).toMatch(/html\.light\s*\{/);
    const block = css.match(/html\.light\s*\{[^}]+\}/)?.[0] ?? "";
    expect(block).toMatch(/--background:\s*0\s+0%\s+100%/);
  });

  it("index.css keeps a dark default (back-compat)", () => {
    const css = readFileSync(join(V2_SRC, "index.css"), "utf8");
    expect(css).toMatch(/:root,\s*\n\s*html\.dark/);
  });

  it("components use semantic tokens, not raw slate-*", () => {
    const offenders: Array<{ path: string; matches: string[] }> = [];
    for (const path of walk(V2_SRC)) {
      const text = readFileSync(path, "utf8");
      const matches = text.match(CHROME_SLATE_RE) ?? [];
      if (matches.length > 0) {
        offenders.push({ path, matches });
      }
    }
    if (offenders.length > 0) {
      const lines = offenders
        .map((o) => `  ${o.path}: ${o.matches.join(", ")}`)
        .join("\n");
      throw new Error(
        `chrome slate-* classes remain in ${offenders.length} file(s). ` +
        `Migrate to bg-background, text-foreground, bg-card, bg-secondary, ` +
        `border-border, text-muted-foreground:\n${lines}`,
      );
    }
  });

  it("App.tsx has exactly one .chrome class", () => {
    const app = readFileSync(join(V2_SRC, "App.tsx"), "utf8");
    const count = (app.match(/"chrome/g) ?? []).length;
    expect(count).toBe(1);
  });
});
