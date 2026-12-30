import { expect, it } from "vitest";
import type { SpanOut } from "./api";
import { mergeMeta, spanMeta } from "./meta";

function span(value: string) {
  return { metadata: { "tracely.metadata.value": value } } as unknown as SpanOut;
}

it.each(["NaN", "Infinity", "-Infinity", "0098231", "1.0", "0x10", "1e3", "-0"])(
  "preserves the metadata label %s through JSON serialization",
  (value) => {
    expect(spanMeta(span(value)).value).toBe(value);
    expect(JSON.stringify(mergeMeta([span(value)]))).toBe(JSON.stringify({ value }));
  },
);

it("still decodes finite numbers, booleans and structured metadata", () => {
  expect(spanMeta(span("-2.5")).value).toBe(-2.5);
  expect(spanMeta(span("false")).value).toBe(false);
  expect(spanMeta(span('{"count":3}')).value).toEqual({ count: 3 });
});
