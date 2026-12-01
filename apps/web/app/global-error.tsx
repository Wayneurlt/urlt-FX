"use client";

/** Last resort when the root layout itself fails; renders its own <html> with inline styles. */
export default function GlobalError({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <html lang="en">
      <body style={{ margin: 0, minHeight: "100vh", display: "grid", placeItems: "center", background: "#eceee9", color: "#1f2b28", fontFamily: "system-ui, sans-serif" }}>
        <div role="alert" style={{ maxWidth: 360, padding: 24, textAlign: "center" }}>
          <h1 style={{ fontSize: 16, margin: "0 0 8px" }}>urlt-FX could not start</h1>
          <p style={{ fontSize: 14, opacity: 0.7, margin: "0 0 16px" }}>Reload the page. If this keeps happening, check the deployment logs.</p>
          <button type="button" onClick={reset} style={{ padding: "6px 14px", borderRadius: 6, border: "1px solid #3f5e57", background: "transparent", color: "inherit", cursor: "pointer" }}>
            Try again
          </button>
        </div>
      </body>
    </html>
  );
}
