import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ExpiryBadge } from "./ExpiryBadge";

describe("ExpiryBadge", () => {
  it("renders nothing outside the warning window", () => {
    const { container } = render(<ExpiryBadge item={{ expiresAt: "2027-05-01T00:00:00Z", expiryStatus: null, expiresInDays: 160 }} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("warns with the days left and the removal date", () => {
    render(<ExpiryBadge item={{ expiresAt: "2026-11-29T00:00:00Z", expiryStatus: "expiring", expiresInDays: 1 }} />);
    expect(screen.getByText("Expires in 1 day")).toHaveAttribute("title", expect.stringContaining("will be removed"));
  });

  it("marks expired recordings", () => {
    render(<ExpiryBadge item={{ expiresAt: "2026-11-01T00:00:00Z", expiryStatus: "expired", expiresInDays: -3 }} />);
    expect(screen.getByText("Expired")).toHaveClass("mcl-badge--danger");
  });
});
