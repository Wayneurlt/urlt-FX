import type { Metadata, Viewport } from "next";
import "./globals.css";
import { Providers } from "@/components/layout/providers";

export const metadata: Metadata = {
  title: { default: "urlt-FX Operations", template: "%s · urlt-FX" },
  description: "Forex trading operations terminal",
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  themeColor: "#3f5e57",
  colorScheme: "light",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
