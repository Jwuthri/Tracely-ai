import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { incidentDemo as demo, demoSnapshot, recordDemoStep } from "@/app/lib/incidentDemo";
import { PetriPlayground } from "./PetriPlayground";
import { PetriAutopilot } from "./PetriAutopilot";
import { CandidateVerification } from "./CandidateVerification";
import { IncidentJourney } from "./IncidentJourney";

it("carries the fictional incident across routes and invalidates a withdrawn fix",()=>{
  recordDemoStep("reset");
  const network=vi.spyOn(globalThis,"fetch").mockRejectedValue(new Error("Unexpected live request"));
  try {
    const view=render(<PetriPlayground demo agents={[demo.agent]} initialAgent={demo.agent}/>);
    fireEvent.click(screen.getByRole("button",{name:/Run test/}));
    expect(screen.getByRole("link",{name:/Explore variants/})).toHaveAttribute("href",demo.autopilot);
    view.rerender(<PetriAutopilot demo/>);
    fireEvent.click(screen.getByText("Simulate next scan"));
    expect(screen.getByRole("link",{name:/Verify a candidate/})).toHaveAttribute("href",demo.verify);
    view.rerender(<CandidateVerification demo/>);
    expect(screen.getByRole("status")).toHaveTextContent("BLOCK");
    fireEvent.click(screen.getByLabelText(/Reuse the original/));
    expect(screen.getByRole("status")).toHaveTextContent("PASS");
    expect(screen.getByRole("link",{name:/Review release/})).toHaveAttribute("href",demo.confidence);
    view.unmount();
    recordDemoStep("reviewed");
    expect(demoSnapshot()).toBe("reproduced,explored,verified,reviewed");
    render(<CandidateVerification demo/>);
    fireEvent.click(screen.getByLabelText(/Reuse the original/));
    expect(demoSnapshot()).toBe("reproduced,explored");
    render(<IncidentJourney/>);
    fireEvent.click(screen.getByText("Reset progress"));
    expect(demoSnapshot()).toBe("");
    expect(network).not.toHaveBeenCalled();
  } finally { network.mockRestore(); }
});
