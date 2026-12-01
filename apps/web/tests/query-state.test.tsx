import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryState } from "@/components/common/states";
import { ApiError } from "@/lib/api/client";

const refetch = () => undefined;
const err = new ApiError(502, "http_502", "The API server is unavailable (HTTP 502).", null);

describe("QueryState", () => {
  it("shows an error with retry when nothing has loaded yet", () => {
    render(<QueryState query={{ data: undefined, isLoading: false, error: err, refetch }}>{() => <p>content</p>}</QueryState>);
    expect(screen.getByRole("alert")).toHaveTextContent("API server is unavailable");
    expect(screen.queryByText("content")).not.toBeInTheDocument();
  });

  it("keeps the last loaded data visible when a refresh fails", () => {
    render(<QueryState query={{ data: 42, isLoading: false, error: err, refetch }}>{(n) => <p>value {n}</p>}</QueryState>);
    expect(screen.getByText("value 42")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Showing the last loaded data");
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });
});
