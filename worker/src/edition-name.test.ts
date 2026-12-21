import { expect, it } from "vitest";
import { buildIndex, getTournament, historicalForFamily, searchTournaments } from "./tools";

it("finds the Philadelphia edition by either name without splitting DC history", () => {
  const data = {
    generated: "2026-12-21",
    tournaments: [2026, 2027].map(year => ({
      family: "DC International", year, event_start: null, event_end: null, current_count: 10,
    })),
  };
  const expected = {id: "dc-international-2027", name: "Philadelphia International 2027"};
  for (const family of ["Philadelphia International", "DC International"]) {
    expect(getTournament(data, {name: family + " 2027"})).toMatchObject(expected);
    expect(searchTournaments(data, {family, year: 2027})).toMatchObject({tournaments: [expected]});
    expect(historicalForFamily(data, {family})).toMatchObject({
      family: "DC International", series: [{year: 2026}, {year: 2027}],
    });
  }
  expect(buildIndex(data)).toContain("Philadelphia International 2027");
  expect(buildIndex(data)).toContain("DC International 2026");
});
