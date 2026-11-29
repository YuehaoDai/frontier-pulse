import { describe, expect, it } from "vitest";
import { readRoute, writeRoute } from "../src/navigation.ts";

describe("edition routes", () => {
  it("parses a report deep link and rejects impossible dates and blank items", () => {
    expect(readRoute(new URL("https://example.com/?date=2026-11-28&item=report#briefing")))
      .toEqual({ domain: null, view: "briefing", date: "2026-11-28", item: "report" });
    expect(readRoute(new URL("https://example.com/?date=2026-02-29&item=%20#briefing")))
      .toEqual({ domain: null, view: "briefing", date: null, item: null });
  });

  it("keeps edition on other tabs and omits the current date from the URL", () => {
    const url = new URL("https://example.com/");
    writeRoute(url, "ai", "briefing", "2026-11-28", "report", "2026-11-29");
    expect(url.search + url.hash).toBe("?domain=ai&date=2026-11-28&item=report#briefing");
    writeRoute(url, "ai", "extensions", "2026-11-28", "report", "2026-11-29");
    expect(url.search + url.hash).toBe("?domain=ai&date=2026-11-28#extensions");
    writeRoute(url, "ai", "briefing", "2026-11-29", null, "2026-11-29");
    expect(url.search + url.hash).toBe("?domain=ai#briefing");
  });
});
