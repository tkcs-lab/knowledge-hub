import "../../shared/theme/jsdomPolyfills";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { uiConfig } from "../../shared/mocks/hub/session";
import { BrandingProvider } from "../../shared/theme/BrandingProvider";
import SignIn from "./SignIn";

describe("SignIn", () => {
  it("shows the name, the welcome text and a Sign in link to /auth/login", () => {
    render(
      <BrandingProvider config={uiConfig}>
        <SignIn />
      </BrandingProvider>,
    );
    expect(screen.getByText("Example Knowledge")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Corporate knowledge in one place");
    expect(screen.getByText("Find, read and trust what the company knows.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Sign in" }).getAttribute("href")).toBe("/auth/login");
  });
});
