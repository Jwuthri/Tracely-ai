import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { ScoreCoverage } from "./ScoreCoverage";

it("shows partial comparisons and names missing and errored evaluators", () => {
  render(<ScoreCoverage detail={{ score_comparison: {
    compared: 1, expected: 3, missing: ["helpfulness"], errored: ["safety"],
  } }} />);
  expect(screen.getByText("1/3 scores compared")).toBeInTheDocument();
  expect(screen.getByText(/Missing score for helpfulness/)).toBeInTheDocument();
  expect(screen.getByText(/Evaluation error for safety/)).toBeInTheDocument();
});

it("distinguishes first runs from older gates with no recorded evidence", () => {
  const { container, rerender } = render(<ScoreCoverage detail={{}} />);
  expect(container).toBeEmptyDOMElement();
  rerender(<ScoreCoverage detail={{ score_comparison: {
    compared: 0, expected: 0, missing: [], errored: [],
  } }} />);
  expect(screen.getByText("No comparable baseline")).toBeInTheDocument();
});
