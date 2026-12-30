/**
 * relativeTime.test.ts — formatter cases for the dashboard's
 * lastModified column.
 */

import { describe, expect, it } from "vitest";
import { relativeTime } from "./relativeTime";

const NOW = new Date("2026-09-08T13:00:00Z");

describe("relativeTime", () => {
  it("just now for sub-45-second deltas", () => {
    expect(relativeTime("2026-09-08T12:59:30Z", NOW)).toBe("just now");
    expect(relativeTime("2026-09-08T13:00:00Z", NOW)).toBe("just now");
  });

  it("minutes", () => {
    expect(relativeTime("2026-09-08T12:57:00Z", NOW)).toBe("3m ago");
    expect(relativeTime("2026-09-08T12:30:00Z", NOW)).toBe("30m ago");
  });

  it("hours", () => {
    expect(relativeTime("2026-09-08T11:00:00Z", NOW)).toBe("2h ago");
    expect(relativeTime("2026-09-08T00:00:00Z", NOW)).toBe("13h ago");
  });

  it("days", () => {
    expect(relativeTime("2026-09-06T13:00:00Z", NOW)).toBe("2d ago");
    expect(relativeTime("2026-09-03T13:00:00Z", NOW)).toBe("5d ago");
  });

  it("weeks for 7-29 days", () => {
    expect(relativeTime("2026-09-01T13:00:00Z", NOW)).toBe("1w ago");
    expect(relativeTime("2026-08-25T13:00:00Z", NOW)).toBe("2w ago");
  });

  it("falls back to Mon DD for older timestamps", () => {
    expect(relativeTime("2026-04-15T13:00:00Z", NOW)).toBe("Apr 15");
  });

  it("returns the input for unparseable input rather than crashing", () => {
    expect(relativeTime("not-a-date", NOW)).toBe("not-a-date");
  });

  it("future timestamps render as just now", () => {
    expect(relativeTime("2026-09-08T14:00:00Z", NOW)).toBe("just now");
  });
});
