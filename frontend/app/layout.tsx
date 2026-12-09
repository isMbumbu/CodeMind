import type { Metadata } from "next";
import "./globals.css";
export const metadata: Metadata = { title: "CodeMind — Understand your codebase", description: "Ask grounded questions about your code." };
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) { return <html lang="en"><body>{children}</body></html>; }
