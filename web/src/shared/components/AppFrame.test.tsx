import "../theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { uiConfig } from "../mocks/hub/session";
import { BrandingProvider } from "../theme/BrandingProvider";
import AppFrame from "./AppFrame";
import StatusPage from "./StatusPage";

function renderFrame() {
  return render(
    <BrandingProvider config={uiConfig}>
      <MemoryRouter>
        <AppFrame navbar={<div>nav</div>}>
          <StatusPage kind="empty" title="Home" />
        </AppFrame>
      </MemoryRouter>
    </BrandingProvider>,
  );
}

describe("AppFrame", () => {
  it("has a skip link to the main content", () => {
    renderFrame();
    const skip = screen.getByText("Skip to content");
    expect(skip.getAttribute("href")).toBe("#main-content");
    expect(document.getElementById("main-content")).toBeTruthy();
  });

  it("shows the name, the Sample data badge and moves focus to the h1", () => {
    renderFrame();
    expect(screen.getByText("Example Knowledge")).toBeTruthy();
    expect(screen.getByText("Sample data")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1 }));
  });
});

describe("StatusPage", () => {
  it("has the fixed texts", () => {
    render(
      <MantineProvider>
        <StatusPage kind="500" reference="abc" />
      </MantineProvider>,
    );
    expect(screen.getByText("Something went wrong. Reference: abc")).toBeTruthy();
  });
});
