import { expect, it } from "vitest";
import { columns, guess, isBlank } from "./datasets";

it("reads CSV headers, including quotes, a BOM and an unnamed index column", () => {
  expect(columns('\uFEFF,"Question, full","a ""b"""\r\n0,x,y', "csv")).toEqual(["Question, full", 'a "b"']);
  expect(columns("input", "csv")).toEqual(["input"]);
});

it("reads every key used by the JSONL rows and leaves bad files to the server", () => {
  expect(columns('{"q":1}\n\n{"q":2,"answer":3}\n', "jsonl")).toEqual(["q", "answer"]);
  expect(columns("not json", "jsonl")).toEqual([]);
});

it("guesses the columns and never uses one twice", () => {
  expect(guess(["id", "Question", "Answer"])).toEqual({ input: "Question", expected: "Answer" });
  expect(guess(["ticket", "team"])).toEqual({ input: "ticket", expected: "" });
  expect(guess(["output"])).toEqual({ input: "output", expected: "" });
});

it("only treats untouched rows as blank", () => {
  expect(isBlank({ input: "", expected: null })).toBe(true);
  expect(isBlank({ input: "", expected: "x" })).toBe(false);
  expect(isBlank({ input: "", expected: null, note: "todo" })).toBe(false);
});
