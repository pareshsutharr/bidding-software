import type { Metadata } from "next";
import localFont from "next/font/local";
import { Providers } from "@/components/providers";
import "./globals.css";

const geist = localFont({ src: "./fonts/Geist-Variable.woff2", variable: "--font-geist", weight: "100 900" });

export const metadata: Metadata = {
  title: { default: "GeM Bids", template: "%s · GeM Bids" },
  description: "Find, prepare and track GeM bids",
  robots: { index: false, follow: false },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={geist.variable}>
      <body className="min-h-dvh bg-background text-sm text-foreground antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
