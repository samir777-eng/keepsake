"use client";

import { useEffect } from "react";
import { listItems } from "@/lib/db";

export default function AboutPage() {
  useEffect(() => {
    listItems();
  }, []);
  return <main>About</main>;
}
