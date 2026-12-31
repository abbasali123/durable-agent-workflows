import { parseRoute, span, until, usd } from "./utils";

test("span formats durations", () => {
  expect(span(45)).toBe("45s");
  expect(span(125)).toBe("2m 5s");
  expect(span(3 * 3600 + 600)).toBe("3h 10m");
  expect(span(2 * 86400 + 4 * 3600)).toBe("2d 4h");
  expect(span(-5)).toBe("0s");
});
test("parseRoute", () => {
  expect(parseRoute("#/requests/req-ab12")).toEqual({ name: "request", id: "req-ab12" });
  expect(parseRoute("#/inbox").name).toBe("inbox");
  expect(parseRoute("").name).toBe("requests");
});
test("until and usd", () => {
  expect(until("2030-01-01T00:00:10Z", Date.parse("2030-01-01T00:00:00Z"))).toBe(10);
  expect(until(null)).toBeNull();
  expect(usd(2400)).toBe("$2,400");
});
