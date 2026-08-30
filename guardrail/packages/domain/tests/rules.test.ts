/**
 * Rule-engine tests.
 *
 * Per the plan, this is the engineering foundation: the rules must be
 * deterministic and provable without touching Google, a database or a UI.
 * The awkward cases (midnight crossings, all-day events, DST, cancellations)
 * get as much attention as the happy path, because those are what make a
 * scheduling engine quietly wrong.
 */

import { describe, expect, it } from "vitest";
import {
  DEFAULT_PREFERENCES,
  analyzeSchedule,
  checkPlan,
  type NormalizedEvent,
  type WarningType,
} from "../src/index.js";

const TZ = "Europe/London";

/** Build an event from local wall-clock times in TZ (offset supplied by caller). */
function ev(
  id: string,
  date: string,
  start: string,
  end: string,
  opts: Partial<NormalizedEvent> = {},
): NormalizedEvent {
  return {
    id,
    start: `${date}T${start}:00+01:00`,
    end: `${date}T${end}:00+01:00`,
    allDay: false,
    classification: "social",
    ...opts,
  };
}

const types = (ws: { type: WarningType }[]) => ws.map((w) => w.type);
const has = (ws: { type: WarningType }[], t: WarningType) => types(ws).includes(t);

// Generous defaults so unrelated rules stay quiet unless a test wants them.
const PREFS = {
  ...DEFAULT_PREFERENCES,
  timezone: TZ,
  preferredWeeklySocialCommitments: 99,
  minimumFreeEvenings: 0,
  minimumGapMinutes: 0,
  latestPreferredSocialStart: "23:59",
};

describe("consecutive social days", () => {
  it("says nothing for an empty calendar", () => {
    const a = analyzeSchedule([], PREFS);
    expect(a.warnings).toEqual([]);
    expect(a.status).toBe("healthy");
    expect(a.totals.socialDays).toBe(0);
  });

  it("allows one social day", () => {
    const a = analyzeSchedule([ev("a", "2026-09-01", "19:00", "22:00")], PREFS);
    expect(has(a.warnings, "CONSECUTIVE_SOCIAL_DAYS")).toBe(false);
  });

  it("allows exactly the preferred maximum", () => {
    const a = analyzeSchedule(
      [ev("a", "2026-09-01", "19:00", "22:00"), ev("b", "2026-09-02", "19:00", "22:00")],
      PREFS,
    );
    expect(has(a.warnings, "CONSECUTIVE_SOCIAL_DAYS")).toBe(false);
    expect(a.totals.longestSocialStreak).toBe(2);
  });

  it("warns on one more than the maximum", () => {
    const a = analyzeSchedule(
      [
        ev("a", "2026-09-01", "19:00", "22:00"),
        ev("b", "2026-09-02", "19:00", "22:00"),
        ev("c", "2026-09-03", "19:00", "22:00"),
      ],
      PREFS,
    );
    expect(has(a.warnings, "CONSECUTIVE_SOCIAL_DAYS")).toBe(true);
    expect(a.totals.longestSocialStreak).toBe(3);
  });

  it("escalates to critical as the streak grows", () => {
    const events = ["01", "02", "03", "04"].map((d, i) =>
      ev(`e${i}`, `2026-09-${d}`, "19:00", "22:00"),
    );
    const w = analyzeSchedule(events, PREFS).warnings.find(
      (x) => x.type === "CONSECUTIVE_SOCIAL_DAYS",
    );
    expect(w?.severity).toBe("critical");
  });

  it("a free day breaks the streak", () => {
    const a = analyzeSchedule(
      [
        ev("a", "2026-09-01", "19:00", "22:00"),
        ev("b", "2026-09-02", "19:00", "22:00"),
        // 3rd is free
        ev("c", "2026-09-04", "19:00", "22:00"),
      ],
      PREFS,
    );
    expect(has(a.warnings, "CONSECUTIVE_SOCIAL_DAYS")).toBe(false);
  });

  it("ignores non-social events entirely", () => {
    const a = analyzeSchedule(
      ["01", "02", "03"].map((d, i) =>
        ev(`w${i}`, `2026-09-${d}`, "09:00", "17:00", { classification: "work" }),
      ),
      PREFS,
    );
    expect(a.totals.socialDays).toBe(0);
    expect(a.warnings).toEqual([]);
  });

  it("ignores cancelled events", () => {
    const a = analyzeSchedule(
      [
        ev("a", "2026-09-01", "19:00", "22:00"),
        ev("b", "2026-09-02", "19:00", "22:00", { status: "cancelled" }),
        ev("c", "2026-09-03", "19:00", "22:00"),
      ],
      PREFS,
    );
    expect(has(a.warnings, "CONSECUTIVE_SOCIAL_DAYS")).toBe(false);
    expect(a.totals.socialCommitments).toBe(2);
  });

  it("counts several events on one day as a single social day", () => {
    const a = analyzeSchedule(
      [
        ev("a", "2026-09-01", "12:00", "13:00"),
        ev("b", "2026-09-01", "19:00", "22:00"),
        ev("c", "2026-09-01", "22:30", "23:30"),
      ],
      PREFS,
    );
    expect(a.totals.socialDays).toBe(1);
    expect(a.totals.socialCommitments).toBe(3);
    expect(has(a.warnings, "CONSECUTIVE_SOCIAL_DAYS")).toBe(false);
  });
});

describe("events crossing midnight", () => {
  it("occupies both days", () => {
    const a = analyzeSchedule(
      [
        {
          id: "party",
          start: "2026-09-01T21:00:00+01:00",
          end: "2026-09-02T02:00:00+01:00",
          allDay: false,
          classification: "social",
        },
      ],
      PREFS,
    );
    expect(a.totals.socialDays).toBe(2);
  });

  it("a party into the small hours can complete a 3-day streak", () => {
    const a = analyzeSchedule(
      [
        ev("a", "2026-08-31", "19:00", "22:00"),
        {
          id: "party",
          start: "2026-09-01T21:00:00+01:00",
          end: "2026-09-02T02:00:00+01:00",
          allDay: false,
          classification: "social",
        },
      ],
      PREFS,
    );
    // 31st, 1st, 2nd — the crossing is what makes it three.
    expect(a.totals.longestSocialStreak).toBe(3);
    expect(has(a.warnings, "CONSECUTIVE_SOCIAL_DAYS")).toBe(true);
  });

  it("an event ending exactly at midnight does not claim the next day", () => {
    const a = analyzeSchedule(
      [
        {
          id: "a",
          start: "2026-09-01T19:00:00+01:00",
          end: "2026-09-02T00:00:00+01:00",
          allDay: false,
          classification: "social",
        },
      ],
      PREFS,
    );
    expect(a.totals.socialDays).toBe(1);
  });
});

describe("all-day events", () => {
  it("counts as a social day", () => {
    const a = analyzeSchedule(
      [
        {
          id: "wedding",
          start: "2026-09-05T00:00:00+01:00",
          end: "2026-09-06T00:00:00+01:00",
          allDay: true,
          classification: "social",
        },
      ],
      PREFS,
    );
    expect(a.totals.socialDays).toBe(1);
    expect(a.days.find((d) => d.date === "2026-09-05")?.isSocial).toBe(true);
  });

  it("occupies the evening, so it isn't a free evening", () => {
    const a = analyzeSchedule(
      [
        {
          id: "wedding",
          start: "2026-09-05T00:00:00+01:00",
          end: "2026-09-06T00:00:00+01:00",
          allDay: true,
          classification: "social",
        },
      ],
      PREFS,
    );
    expect(a.days.find((d) => d.date === "2026-09-05")?.hasFreeEvening).toBe(false);
  });

  it("never raises a late-start warning (it has no start time)", () => {
    const a = analyzeSchedule(
      [
        {
          id: "wedding",
          start: "2026-09-05T00:00:00+01:00",
          end: "2026-09-06T00:00:00+01:00",
          allDay: true,
          classification: "social",
        },
      ],
      { ...PREFS, latestPreferredSocialStart: "20:00" },
    );
    expect(has(a.warnings, "LATE_START")).toBe(false);
  });
});

describe("weekly social load", () => {
  const prefs = { ...PREFS, preferredWeeklySocialCommitments: 3 };

  it("stays quiet at the preferred number", () => {
    const a = analyzeSchedule(
      [
        ev("a", "2026-09-01", "19:00", "22:00"),
        ev("b", "2026-09-03", "19:00", "22:00"),
        ev("c", "2026-09-05", "19:00", "22:00"),
      ],
      prefs,
    );
    expect(has(a.warnings, "WEEKLY_SOCIAL_LOAD")).toBe(false);
  });

  it("warns above it", () => {
    const a = analyzeSchedule(
      [
        ev("a", "2026-09-01", "19:00", "22:00"),
        ev("b", "2026-09-02", "19:00", "22:00"),
        ev("c", "2026-09-04", "19:00", "22:00"),
        ev("d", "2026-09-06", "19:00", "22:00"),
      ],
      prefs,
    );
    expect(has(a.warnings, "WEEKLY_SOCIAL_LOAD")).toBe(true);
  });

  it("uses a rolling window, not the calendar week", () => {
    // Sat/Sun then Mon/Tue/Wed — no ISO week has 4, but 7 rolling days do.
    const a = analyzeSchedule(
      [
        ev("a", "2026-09-05", "19:00", "22:00"),
        ev("b", "2026-09-06", "19:00", "22:00"),
        ev("c", "2026-09-07", "19:00", "22:00"),
        ev("d", "2026-09-08", "19:00", "22:00"),
      ],
      prefs,
    );
    expect(has(a.warnings, "WEEKLY_SOCIAL_LOAD")).toBe(true);
  });

  it("reports one warning per distinct set, not one per day", () => {
    const a = analyzeSchedule(
      [
        ev("a", "2026-09-01", "19:00", "22:00"),
        ev("b", "2026-09-02", "19:00", "22:00"),
        ev("c", "2026-09-03", "19:00", "22:00"),
        ev("d", "2026-09-04", "19:00", "22:00"),
      ],
      prefs,
    );
    const overloads = a.warnings.filter((w) => w.type === "WEEKLY_SOCIAL_LOAD");
    expect(overloads.length).toBe(1);
  });
});

describe("free evenings", () => {
  const prefs = { ...PREFS, minimumFreeEvenings: 2 };

  it("warns when too few evenings are free", () => {
    // Social every evening for a week.
    const events = Array.from({ length: 7 }, (_, i) =>
      ev(`e${i}`, `2026-09-0${i + 1}`, "19:00", "22:00"),
    );
    const a = analyzeSchedule(events, { ...prefs, maxConsecutiveSocialDays: 99 });
    expect(has(a.warnings, "FEW_FREE_EVENINGS")).toBe(true);
  });

  it("a daytime plan leaves the evening free", () => {
    const events = Array.from({ length: 7 }, (_, i) =>
      ev(`e${i}`, `2026-09-0${i + 1}`, "12:00", "14:00"),
    );
    const a = analyzeSchedule(events, { ...prefs, maxConsecutiveSocialDays: 99 });
    expect(has(a.warnings, "FEW_FREE_EVENINGS")).toBe(false);
    expect(a.totals.freeEvenings).toBe(7);
  });

  it("an event merely touching the window boundary still leaves it free", () => {
    // Ends exactly at 18:00, when the evening starts.
    const events = Array.from({ length: 7 }, (_, i) =>
      ev(`e${i}`, `2026-09-0${i + 1}`, "16:00", "18:00"),
    );
    const a = analyzeSchedule(events, { ...prefs, maxConsecutiveSocialDays: 99 });
    expect(a.totals.freeEvenings).toBe(7);
  });

  it("does not judge a window shorter than 7 days", () => {
    const a = analyzeSchedule(
      [ev("a", "2026-09-01", "19:00", "22:00"), ev("b", "2026-09-02", "19:00", "22:00")],
      prefs,
    );
    expect(has(a.warnings, "FEW_FREE_EVENINGS")).toBe(false);
  });
});

describe("late start", () => {
  const prefs = { ...PREFS, latestPreferredSocialStart: "20:00" };

  it("warns after the preferred latest start", () => {
    const a = analyzeSchedule([ev("a", "2026-09-01", "20:30", "23:00")], prefs);
    expect(has(a.warnings, "LATE_START")).toBe(true);
    expect(a.warnings[0]?.message).toContain("8:30 PM");
  });

  it("is quiet exactly at the boundary", () => {
    const a = analyzeSchedule([ev("a", "2026-09-01", "20:00", "23:00")], prefs);
    expect(has(a.warnings, "LATE_START")).toBe(false);
  });

  it("ignores late non-social events", () => {
    const a = analyzeSchedule(
      [ev("a", "2026-09-01", "21:00", "23:00", { classification: "work" })],
      prefs,
    );
    expect(has(a.warnings, "LATE_START")).toBe(false);
  });

  it("does not fire twice for one event spanning midnight", () => {
    const a = analyzeSchedule(
      [
        {
          id: "party",
          start: "2026-09-01T21:00:00+01:00",
          end: "2026-09-02T02:00:00+01:00",
          allDay: false,
          classification: "social",
        },
      ],
      prefs,
    );
    expect(a.warnings.filter((w) => w.type === "LATE_START").length).toBe(1);
  });
});

describe("short gap", () => {
  const prefs = { ...PREFS, minimumGapMinutes: 90 };

  it("warns when commitments are stacked too tightly", () => {
    const a = analyzeSchedule(
      [
        ev("work", "2026-09-01", "17:00", "18:30", { classification: "work" }),
        ev("dinner", "2026-09-01", "19:00", "22:00"),
      ],
      prefs,
    );
    expect(has(a.warnings, "SHORT_GAP")).toBe(true);
    expect(a.warnings.find((w) => w.type === "SHORT_GAP")?.message).toContain("30 minutes");
  });

  it("is quiet at exactly the minimum gap", () => {
    const a = analyzeSchedule(
      [
        ev("a", "2026-09-01", "16:00", "17:00", { classification: "work" }),
        ev("b", "2026-09-01", "18:30", "22:00"),
      ],
      prefs,
    );
    expect(has(a.warnings, "SHORT_GAP")).toBe(false);
  });

  it("ignores overlapping events (a different problem)", () => {
    const a = analyzeSchedule(
      [
        ev("a", "2026-09-01", "18:00", "21:00"),
        ev("b", "2026-09-01", "20:00", "22:00"),
      ],
      prefs,
    );
    expect(has(a.warnings, "SHORT_GAP")).toBe(false);
  });

  it("does not compare across different days", () => {
    const a = analyzeSchedule(
      [
        ev("a", "2026-09-01", "22:00", "23:00"),
        ev("b", "2026-09-02", "09:00", "10:00", { classification: "work" }),
      ],
      { ...prefs, maxConsecutiveSocialDays: 99 },
    );
    expect(has(a.warnings, "SHORT_GAP")).toBe(false);
  });
});

describe("early next day", () => {
  const prefs = {
    ...PREFS,
    lateNightThreshold: "23:00",
    earlyNextDayThreshold: "09:00",
    maxConsecutiveSocialDays: 99,
  };

  it("flags a late night before an early start", () => {
    const a = analyzeSchedule(
      [
        ev("drinks", "2026-09-01", "20:00", "23:30"),
        ev("standup", "2026-09-02", "08:00", "09:00", { classification: "work" }),
      ],
      prefs,
    );
    expect(has(a.warnings, "EARLY_NEXT_DAY")).toBe(true);
  });

  it("is informational, never critical", () => {
    const a = analyzeSchedule(
      [
        ev("drinks", "2026-09-01", "20:00", "23:30"),
        ev("standup", "2026-09-02", "08:00", "09:00", { classification: "work" }),
      ],
      prefs,
    );
    expect(a.warnings.find((w) => w.type === "EARLY_NEXT_DAY")?.severity).toBe("info");
  });

  it("stays quiet when the next morning is clear", () => {
    const a = analyzeSchedule(
      [
        ev("drinks", "2026-09-01", "20:00", "23:30"),
        ev("lunch", "2026-09-02", "13:00", "14:00", { classification: "work" }),
      ],
      prefs,
    );
    expect(has(a.warnings, "EARLY_NEXT_DAY")).toBe(false);
  });

  it("stays quiet when the night ends early", () => {
    const a = analyzeSchedule(
      [
        ev("dinner", "2026-09-01", "18:00", "20:00"),
        ev("standup", "2026-09-02", "08:00", "09:00", { classification: "work" }),
      ],
      prefs,
    );
    expect(has(a.warnings, "EARLY_NEXT_DAY")).toBe(false);
  });
});

describe("timezones", () => {
  it("buckets days by the user's zone, not UTC", () => {
    // 23:30 UTC on the 1st is 16:30 on the 1st in Vancouver — same day there,
    // but it would be the 2nd if we bucketed naively in UTC+X.
    const events: NormalizedEvent[] = [
      {
        id: "a",
        start: "2026-09-01T23:30:00Z",
        end: "2026-09-02T00:30:00Z",
        allDay: false,
        classification: "social",
      },
    ];
    const vancouver = analyzeSchedule(events, {
      ...PREFS,
      timezone: "America/Vancouver",
    });
    expect(vancouver.days.every((d) => d.date === "2026-09-01")).toBe(true);
    expect(vancouver.totals.socialDays).toBe(1);
  });

  it("the same instants land on a different date in another zone", () => {
    // 23:30Z on the 1st is already 00:30 on the 2nd in BST, so this identical
    // pair of instants is Tuesday in Vancouver and Wednesday in London. Getting
    // this wrong would mis-count streaks for anyone not on UTC.
    const events: NormalizedEvent[] = [
      {
        id: "a",
        start: "2026-09-01T23:30:00Z",
        end: "2026-09-02T00:30:00Z",
        allDay: false,
        classification: "social",
      },
    ];
    const london = analyzeSchedule(events, { ...PREFS, timezone: "Europe/London" });
    const vancouver = analyzeSchedule(events, { ...PREFS, timezone: "America/Vancouver" });

    expect(london.days.map((d) => d.date)).toEqual(["2026-09-02"]);
    expect(vancouver.days.map((d) => d.date)).toEqual(["2026-09-01"]);
    expect(london.totals.socialDays).toBe(1);
  });

  it("survives a DST transition without losing a day", () => {
    // UK clocks go back on 2026-10-25.
    const a = analyzeSchedule(
      [
        ev("a", "2026-10-24", "19:00", "22:00"),
        {
          id: "b",
          start: "2026-10-25T19:00:00+00:00",
          end: "2026-10-25T22:00:00+00:00",
          allDay: false,
          classification: "social",
        },
        {
          id: "c",
          start: "2026-10-26T19:00:00+00:00",
          end: "2026-10-26T22:00:00+00:00",
          allDay: false,
          classification: "social",
        },
      ],
      PREFS,
    );
    expect(a.totals.socialDays).toBe(3);
    expect(a.totals.longestSocialStreak).toBe(3);
  });
});

describe("determinism and identity", () => {
  const events = [
    ev("a", "2026-09-01", "19:00", "22:00"),
    ev("b", "2026-09-02", "20:30", "23:30"),
    ev("c", "2026-09-03", "19:00", "22:00"),
  ];

  it("gives identical output for identical input", () => {
    const one = analyzeSchedule(events, PREFS);
    const two = analyzeSchedule(events, PREFS);
    expect(JSON.stringify(one)).toBe(JSON.stringify(two));
  });

  it("does not depend on input ordering", () => {
    const forward = analyzeSchedule(events, PREFS);
    const reversed = analyzeSchedule([...events].reverse(), PREFS);
    expect(forward.warnings.map((w) => w.fingerprint)).toEqual(
      reversed.warnings.map((w) => w.fingerprint),
    );
  });

  it("fingerprints ignore wording, so copy edits don't re-notify", () => {
    const w = analyzeSchedule(events, PREFS).warnings[0]!;
    expect(w.fingerprint).not.toContain(w.message);
  });

  it("orders the most severe warning first", () => {
    const a = analyzeSchedule(
      ["01", "02", "03", "04"].map((d, i) => ev(`e${i}`, `2026-09-${d}`, "20:30", "23:00")),
      { ...PREFS, latestPreferredSocialStart: "20:00" },
    );
    expect(a.warnings[0]?.severity).toBe("critical");
  });
});

describe("plan check", () => {
  const existing = [
    ev("a", "2026-09-01", "19:00", "22:00"),
    ev("b", "2026-09-02", "19:00", "22:00"),
  ];

  it("reports only what the new plan causes", () => {
    const candidate = ev("new", "2026-09-03", "19:00", "22:00");
    const result = checkPlan(existing, candidate, PREFS);
    expect(result.newWarnings.map((w) => w.type)).toContain("CONSECUTIVE_SOCIAL_DAYS");
    expect(result.verdict).toBe("caution");
  });

  it("is clear when the plan is well spaced", () => {
    const candidate = ev("new", "2026-09-10", "18:00", "20:00");
    const result = checkPlan(existing, candidate, PREFS);
    expect(result.newWarnings).toEqual([]);
    expect(result.verdict).toBe("clear");
  });

  it("does not re-report warnings the schedule already had", () => {
    const crowded = [
      ...existing,
      ev("c", "2026-09-03", "19:00", "22:00"), // already a 3-day streak
    ];
    const candidate = ev("new", "2026-09-20", "18:00", "20:00");
    const result = checkPlan(crowded, candidate, PREFS);
    expect(result.newWarnings).toEqual([]);
  });
});
